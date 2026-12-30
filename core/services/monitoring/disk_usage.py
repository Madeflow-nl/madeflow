"""Schijfruimte-meting voor de dagelijkse digest (bewaking die niet kan zwijgen).

Waarom dit in de digest staat en niet in een eigen alarm-mail: een drempel-alert
die alleen mailt boven de grens is van buiten niet te onderscheiden van een
drempel-alert die stuk is. Precies dat gebeurde met ``~/bin/disk-alert.sh`` op
prod: het script las een plat ``.env`` dat bij de SOPS-migratie verdween, faalde
daarna elke ochtend stil (de cron gooide stderr weg), en de schijf liep
ongemerkt naar 85%. Een vaste regel in een mail die toch al dagelijks gelezen
wordt, kan niet stilvallen zonder dat het opvalt.

Om dezelfde reden telt ``STATE_ONMEETBAAR`` hier als alarm en niet als "geen
nieuws": een meting die niet lukt is een bewakingsgat, geen groen vinkje.

Leaf-module in de stijl van ``deadman.py``: geen imports uit de digest zelf.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
from dataclasses import dataclass

from django.conf import settings

from core.logging import get_logger

logger = get_logger(__name__)

STATE_OK = "ok"
STATE_KRAP = "krap"  # vanaf WARN_PCT: nog niet urgent, wel plannen
STATE_KRITIEK = "kritiek"  # vanaf CRITICAL_PCT: Postgres kan straks niet meer schrijven
STATE_ONMEETBAAR = "onmeetbaar"  # meting mislukt = bewakingsgat, dus alarm

# States die in de digest aandacht vragen. Alleen "ok" is stil.
ALERT_STATES = frozenset({STATE_KRAP, STATE_KRITIEK, STATE_ONMEETBAAR})

WARN_PCT = 80
CRITICAL_PCT = 90

# Backupserver. Gebruiker en host komen uit de omgeving (HETZNER_STORAGE_USER en
# HETZNER_STORAGE_HOST, beide op de cron-whitelist) en hebben bewust geen standaard in
# de code: een installatie zonder backupserver heeft hier niets in te vullen. Poort,
# sleutel en known_hosts zijn overridebaar via settings.
_SB_PORT = str(getattr(settings, "STORAGEBOX_PORT", 23))
_SB_KEY = getattr(settings, "STORAGEBOX_SSH_KEY", "/root/.ssh/id_rsa")
_SB_KNOWN_HOSTS = getattr(settings, "STORAGEBOX_KNOWN_HOSTS", "/app/scripts/storagebox_known_hosts")
_SSH_TIMEOUT_SEC = 20


@dataclass
class DiskUsage:
    """Schijfgebruik van een enkele opslagplek, klaar voor de digest-template."""

    label: str  # "Server" / "Backupserver"
    state: str  # een van de STATE_*-constanten
    used_bytes: int = 0
    total_bytes: int = 0
    avail_bytes: int = 0  # vrij voor niet-root; ext4 reserveert ~5% voor root
    detail: str = ""  # mensregel, bv. "34 GB van 75 GB" of de foutreden

    @property
    def is_alert(self) -> bool:
        """True als deze plek aandacht vraagt (krap, kritiek of onmeetbaar)."""
        return self.state in ALERT_STATES

    @property
    def pct(self) -> int:
        """Gebruikt percentage, exact zoals ``df`` het rekent. 0 als niets gemeten.

        Bewust ``used / (used + avail)`` en naar boven afgerond, niet
        ``used / total``. Ext4 reserveert circa 5% voor root, dus die twee lopen
        structureel een paar punten uiteen: op de feature-server 38% tegen de 41%
        die ``df -h`` toont. Dat verschil is de verkeerde kant op (alarm gaat te
        laat af) en het zou de mail met de machine laten spreken zodra iemand
        zelf gaat kijken.
        """
        noemer = self.used_bytes + self.avail_bytes
        if noemer <= 0:
            return 0
        return math.ceil(self.used_bytes / noemer * 100)


def _human(num_bytes: int) -> str:
    """Bytes als korte NL-notatie: '8,4 GB', '1,0 TB'. Altijd 1 decimaal.

    Bewust 1024-basis (GiB/TiB) met de korte GB/TB-labels, precies zoals ``df -h``
    het op de server toont. Decimale GB zou van een 75G-schijf "80,5 GB" maken en
    dat matcht niet met wat er bij een controle op de machine zelf op het scherm
    staat.
    """
    tb = 1024**4
    gb = 1024**3
    if num_bytes >= tb:
        return f"{num_bytes / tb:.1f} TB".replace(".", ",")
    return f"{num_bytes / gb:.1f} GB".replace(".", ",")


def _state_for(pct: int) -> str:
    """Drempel-vertaling: >=90 kritiek, >=80 krap, anders ok."""
    if pct >= CRITICAL_PCT:
        return STATE_KRITIEK
    if pct >= WARN_PCT:
        return STATE_KRAP
    return STATE_OK


def _measured(label: str, used: int, total: int, avail: int) -> DiskUsage:
    """Bouw een gemeten rij; detail is altijd 'X van Y' voor de fijne regel."""
    row = DiskUsage(
        label=label,
        state=STATE_OK,
        used_bytes=used,
        total_bytes=total,
        avail_bytes=avail,
    )
    row.state = _state_for(row.pct)
    row.detail = f"{_human(used)} van {_human(total)}"
    return row


def check_server_disk() -> DiskUsage:
    """Schijfgebruik van de host waarop dit draait.

    Waarheid: leest ``/`` via de stdlib, geen subprocess. In de container wijst
    ``/`` naar het overlay-filesystem met de host-schijf eronder, dus de cijfers
    komen overeen met ``df -h /`` op de host zelf, percentage inbegrepen
    (geverifieerd op de feature-server 2026-08-22).
    Mislukt de meting, dan is het resultaat ONMEETBAAR, nooit een stille 0.
    """
    try:
        usage = shutil.disk_usage("/")
    except OSError as exc:
        logger.warning("disk_usage_server_failed", extra={"error": str(exc)})
        return DiskUsage(label="Server", state=STATE_ONMEETBAAR, detail=str(exc))
    return _measured("Server", usage.used, usage.total, usage.free)


def _storagebox_target() -> tuple[str, str]:
    """Gebruiker en host van de backupserver uit de omgeving; leeg als niet ingesteld."""
    return (
        os.environ.get("HETZNER_STORAGE_USER", "").strip(),
        os.environ.get("HETZNER_STORAGE_HOST", "").strip(),
    )


def _storagebox_df_output(user: str, host: str) -> str:
    """Draai ``df -k`` op de Storage Box over SSH en geef de ruwe stdout terug.

    Host-key-pinning en sleutel gelijk aan ``scripts/backup_db.sh``: dezelfde
    verbinding die de backups wegschrijft, dus geen nieuwe route of nieuw
    aanvalsoppervlak. ``-k`` want vaste kilobytes parsen betrouwbaarder dan de
    afgeronde ``-h``-notatie.
    """
    cmd = [
        "ssh",
        "-i",
        _SB_KEY,
        "-p",
        _SB_PORT,
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"UserKnownHostsFile={_SB_KNOWN_HOSTS}",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        f"{user}@{host}",
        "df -k",
    ]
    result = subprocess.run(  # noqa: S603 - vaste argv, geen shell, geen user-input
        cmd,
        capture_output=True,
        text=True,
        timeout=_SSH_TIMEOUT_SEC,
        check=True,
    )
    return result.stdout


def _parse_df_k(output: str) -> tuple[int, int, int]:
    """Haal (gebruikt, totaal, beschikbaar) in bytes uit ``df -k``-uitvoer.

    Waarheid: leest de eerste dataregel (kolom 2 = 1K-blocks totaal, kolom 3 =
    gebruikt, kolom 4 = beschikbaar). Wijkt het formaat af, dan volgt een
    ValueError; de caller vertaalt dat naar ONMEETBAAR in plaats van een
    verzonnen getal.
    """
    lines = [line for line in output.splitlines() if line.strip()]
    if len(lines) < 2:
        raise ValueError("df-uitvoer heeft geen dataregel")
    fields = lines[1].split()
    if len(fields) < 4:
        raise ValueError(f"onverwachte df-regel: {lines[1]!r}")
    total_kb = int(fields[1])
    used_kb = int(fields[2])
    avail_kb = int(fields[3])
    return used_kb * 1024, total_kb * 1024, avail_kb * 1024


def check_storagebox_disk() -> DiskUsage:
    """Schijfgebruik van de offsite Storage Box (waar de backups heen gaan).

    Waarheid: elke fout (timeout, SSH-fout, onbekend df-formaat) wordt
    ONMEETBAAR met de reden erbij. Deze functie gooit nooit, zodat een
    onbereikbare Storage Box de digest niet tegenhoudt.
    """
    user, host = _storagebox_target()
    if not user or not host:
        # Bewaking staat aan maar er is geen doel: dat is een bewakingsgat, geen
        # reden om stil te blijven. Fail-closed, dus zichtbaar in de digest.
        return DiskUsage(
            label="Backupserver",
            state=STATE_ONMEETBAAR,
            detail="HETZNER_STORAGE_USER of HETZNER_STORAGE_HOST niet ingesteld",
        )
    if not os.path.exists(_SB_KEY):
        # Zelfde voorwaarde als scripts/backup_db.sh: geen sleutel, geen poging.
        # Scheelt een zinloze SSH-timeout op dev en in de testsuite. Blijft wel
        # ONMEETBAAR: zonder sleutel loopt de offsite-sync ook niet.
        return DiskUsage(
            label="Backupserver",
            state=STATE_ONMEETBAAR,
            detail=f"geen SSH-sleutel op {_SB_KEY}",
        )
    try:
        used, total, avail = _parse_df_k(_storagebox_df_output(user, host))
    except subprocess.TimeoutExpired:
        return DiskUsage(
            label="Backupserver",
            state=STATE_ONMEETBAAR,
            detail=f"geen antwoord binnen {_SSH_TIMEOUT_SEC}s",
        )
    except subprocess.CalledProcessError as exc:
        reden = (exc.stderr or "").strip().splitlines()
        return DiskUsage(
            label="Backupserver",
            state=STATE_ONMEETBAAR,
            detail=reden[-1] if reden else f"ssh gaf exitcode {exc.returncode}",
        )
    except (OSError, ValueError) as exc:
        return DiskUsage(label="Backupserver", state=STATE_ONMEETBAAR, detail=str(exc))
    return _measured("Backupserver", used, total, avail)


def build_disk_usage() -> list[DiskUsage]:
    """De rijen voor het schijfruimte-blok: de server, en op prod de backupserver.

    De Storage Box-regel hangt aan ``BACKUP_MONITOR_ENABLED=1``, dezelfde vlag die
    ``check_backup_freshness`` gebruikt om alleen op prod scherp te staan. Reden:
    de feature-server draait dezelfde cron en heeft ook een
    ``PLATFORM_DIGEST_EMAIL``, maar mag (terecht) niet bij de prod-backups. Zonder
    deze grens zou die elke nacht een rode "niet gemeten" mailen voor een
    backupserver die hij helemaal niet hoort te maken, en een alarm dat vaak
    onterecht afgaat leert je het te negeren.
    """
    rows = [check_server_disk()]
    if os.environ.get("BACKUP_MONITOR_ENABLED") == "1":
        rows.append(check_storagebox_disk())
    return rows
