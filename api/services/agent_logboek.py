"""Beveiligd agent-logboek: schrijven en de hashketen controleren (ADR-0019 Regel 6).

Per tenant vormen de regels een keten: ``hash = sha256(vorige_hash + canonieke JSON)``. Schrijven
gebeurt onder een advisory lock per tenant, zodat volgnummers geen gaten of dubbelen krijgen. Een
gewijzigde of weggehaalde regel breekt de keten vanaf dat volgnummer; ``controleer_keten`` vindt
het eerste kapotte volgnummer.

In ``voor`` en ``na`` mogen geen persoons- of geheime gegevens: sleutels zoals e-mail, telefoon,
wachtwoord, token of IBAN, en waarden die op een mailadres lijken, worden geweigerd.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from api.models import AgentLogboek, AgentLogboekIP
from core.models import Tenant

LOCK_NAAMRUIMTE = 4019  # vaste eerste sleutel voor pg_advisory_xact_lock(int, int)
BLOK = 1000

VERBODEN_SLEUTELS = frozenset(
    {
        "email",
        "e_mail",
        "mail",
        "mailadres",
        "telefoon",
        "phone",
        "telefoonnummer",
        "wachtwoord",
        "password",
        "token",
        "secret",
        "geheim",
        "totp",
        "code_totp",
        "iban",
        "api_key",
        "api_sleutel",
    }
)
MAILADRES = re.compile(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", re.IGNORECASE)

# Velden die in de hash meegaan, in vaste volgorde. Nieuwe velden alleen achteraan toevoegen.
KETEN_VELDEN = (
    "tenant_id",
    "volgnummer",
    "tijd",
    "sleutel_id",
    "sleutel_label",
    "maker_id",
    "ontgrendel_id",
    "ip_hash",
    "tool",
    "domein",
    "object_type",
    "object_id",
    "voor",
    "na",
    "uitkomst",
    "voorstel_id",
    "terugzetting_van",
    "vorige_hash",
)


class LogboekFout(Exception):
    """De regel bevat gegevens die niet in het logboek mogen."""


@dataclass(frozen=True)
class Regel:
    """Wat een aanroeper wil vastleggen; ``schrijf`` vult volgnummer, tijd en hashes aan."""

    tool: str
    domein: str
    uitkomst: str
    sleutel_id: int | None = None
    sleutel_label: str = ""
    maker_id: int | None = None
    ontgrendel_id: int | None = None
    ip: str | None = None
    object_type: str = ""
    object_id: str = ""
    voor: dict[str, Any] | None = None
    na: dict[str, Any] | None = None
    voorstel_id: int | None = None
    terugzetting_van: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def ip_hash(ip: str | None) -> str:
    """HMAC van het IP met de SECRET_KEY: vergelijkbaar, maar niet terug te rekenen."""
    if not ip:
        return ""
    return hmac.new(
        settings.SECRET_KEY.encode(), f"agent-logboek-ip:{ip}".encode(), hashlib.sha256
    ).hexdigest()


def controleer_privacy(waarde: Any, pad: str = "") -> None:
    if isinstance(waarde, dict):
        for sleutel, sub in waarde.items():
            if str(sleutel).lower() in VERBODEN_SLEUTELS:
                raise LogboekFout(f"Veld '{pad}{sleutel}' mag niet in het logboek.")
            controleer_privacy(sub, f"{pad}{sleutel}.")
    elif isinstance(waarde, list):
        for i, sub in enumerate(waarde):
            controleer_privacy(sub, f"{pad}{i}.")
    elif isinstance(waarde, str) and MAILADRES.search(waarde):
        raise LogboekFout(f"Veld '{pad.rstrip('.')}' lijkt een mailadres te bevatten.")


def _tijd_tekst(tijd: datetime) -> str:
    return tijd.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def bereken_hash(regel: AgentLogboek) -> str:
    """Hash van één regel: sha256 van vorige_hash plus de canonieke JSON van de keten-velden."""
    inhoud = {}
    for veld in KETEN_VELDEN:
        waarde = getattr(regel, veld)
        inhoud[veld] = _tijd_tekst(waarde) if isinstance(waarde, datetime) else waarde
    tekst = json.dumps(inhoud, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256((regel.vorige_hash + tekst).encode()).hexdigest()


def _lock(tenant_id: int) -> None:
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [LOCK_NAAMRUIMTE, tenant_id])


def schrijf(tenant: Tenant, regel: Regel) -> AgentLogboek:
    """Voeg één regel toe aan de keten van ``tenant``. Atomair en zonder gaten."""
    # audit: geen gebruikersactie - dit is zelf het audit-logboek van de agent-ingang
    controleer_privacy(regel.voor)
    controleer_privacy(regel.na)
    controleer_privacy(regel.extra)
    na = dict(regel.na or {})
    if regel.extra:
        na["_extra"] = regel.extra
    with transaction.atomic():
        _lock(tenant.pk)
        laatste = (
            AgentLogboek.objects.filter(tenant=tenant)
            .order_by("-volgnummer")
            .values_list("volgnummer", "hash")
            .first()
        )
        volgnummer, vorige = (laatste[0] + 1, laatste[1]) if laatste else (1, "")
        nieuw = AgentLogboek(
            tenant=tenant,
            volgnummer=volgnummer,
            tijd=timezone.now(),
            sleutel_id=regel.sleutel_id,
            sleutel_label=regel.sleutel_label,
            maker_id=regel.maker_id,
            ontgrendel_id=regel.ontgrendel_id,
            ip_hash=ip_hash(regel.ip),
            tool=regel.tool,
            domein=regel.domein,
            object_type=regel.object_type,
            object_id=str(regel.object_id),
            voor=regel.voor,
            na=na or None,
            uitkomst=regel.uitkomst,
            voorstel_id=regel.voorstel_id,
            terugzetting_van=regel.terugzetting_van,
            vorige_hash=vorige,
        )
        nieuw.hash = bereken_hash(nieuw)
        nieuw.save(force_insert=True)
        if regel.ip:
            AgentLogboekIP.objects.create(tenant=tenant, logboek_volgnummer=volgnummer, ip=regel.ip)
    return nieuw


def controleer_keten(tenant: Tenant, vanaf: int = 1, vorige_hash: str = "") -> int | None:
    """Reken de keten van ``tenant`` na. Geeft het eerste kapotte volgnummer, of None.

    Kapot is: een gat in de volgnummers, een ``vorige_hash`` die niet aansluit, of een ``hash``
    die niet klopt met de inhoud. ``vanaf`` en ``vorige_hash`` laten de controle beginnen bij
    een eerder anker. Leest in blokken van ``BLOK`` regels.
    """
    verwacht = vanaf
    vorige = vorige_hash
    qs = AgentLogboek.objects.filter(tenant=tenant, volgnummer__gte=vanaf).order_by("volgnummer")
    for regel in qs.iterator(chunk_size=BLOK):
        if regel.volgnummer != verwacht or regel.vorige_hash != vorige:
            return verwacht
        if bereken_hash(regel) != regel.hash:
            return int(regel.volgnummer)
        vorige = regel.hash
        verwacht += 1
    return None


def laatste(tenant: Tenant) -> tuple[int, str]:
    """Volgnummer en hash van de laatste regel; (0, "") bij een lege keten."""
    rij = (
        AgentLogboek.objects.filter(tenant=tenant)
        .order_by("-volgnummer")
        .values_list("volgnummer", "hash")
        .first()
    )
    return (rij[0], rij[1]) if rij else (0, "")
