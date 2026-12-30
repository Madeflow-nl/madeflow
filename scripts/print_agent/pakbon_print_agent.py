#!/usr/bin/env python3
"""Pakbon-print-agent: haalt om 05:00 de pakbonnen van vandaag op en print ze.

Draait als host-script (buiten Docker) op de server in de bakkerij, alleen met
de Python-standaardbibliotheek. Flow: printerstatus lezen, PDF ophalen bij
MadeFlow (drie pogingen), naar de CUPS-queue sturen op A5, tien minuten
meekijken, bij papier-op, storing of mislukt ophalen precies een push naar de
Home Assistant-app. Elke run een logregel; de PDF blijft nooit op schijf.

Exit-codes: 0 klaar (of niets te printen), 1 print- of ophaalfout na push,
2 configfout. Gebruik: ``pakbon_print_agent.py print [--datum YYYY-MM-DD]``.

Tweede actie: ``pakbon_print_agent.py productielijst [--start YYYY-MM-DD]
[--dagen N]`` haalt de productielijst (standaard vandaag en morgen) op en print
hem op A4. Bewust kaal: geen bewaking en geen push, alleen een logregel.
"""

from __future__ import annotations

import argparse
import http.client
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal, cast

DEFAULT_ENV_PAD = Path("/etc/madeflow-print-agent.env")
VERPLICHTE_SLEUTELS = ("MADEFLOW_URL", "MADEFLOW_TOKEN", "PRINTER")
DEFAULTS: dict[str, str] = {
    "HA_URL": "http://localhost:8123",
    "HA_TOKEN": "",
    "HA_NOTIFY": "notify/notify",
    "PAPIER_OP_TREFWOORDEN": "media-empty,media-needed",
    "LOG": "/var/log/madeflow-print-agent.log",
    "BEWAAK_SECONDEN": "600",
    "PRODUCTIELIJST_LP_OPTIES": "media=iso_a4_210x297mm",
}
ENDPOINT = "/api/v1/pakbon-print/dag/"
PRODUCTIELIJST_ENDPOINT = "/api/v1/productielijst-print/"
# Cloudflare's Browser Integrity Check geeft error 1010 op de standaard
# "Python-urllib"-User-Agent (gemeten 18 sep 2026); een eigen UA komt wel door.
USER_AGENT = "MadeFlow-PakbonPrintAgent/1.0"
POGINGEN = 3
PAUZE_SECONDEN = 120
OPHAAL_TIMEOUT = 60
PUSH_TIMEOUT = 20
POLL_SECONDEN = 30
MEDIA_PER_FORMAAT = {"A5": "media=iso_a5_148x210mm", "A4": "media=iso_a4_210x297mm"}
STORING_TREFWOORDEN = ("media-jam", "jam", "door-open", "cover-open", "toner-empty", "stopped")

Toestand = Literal["schoon", "papier_op", "storing"]
Uitkomst = Literal["klaar", "papier_op", "storing", "wachtrij", "afgebroken"]

logger = logging.getLogger("madeflow.print_agent")


class ConfigFout(Exception):
    """De omgeving is onvolledig of onleesbaar; de agent kan niet starten."""


class OphaalFout(Exception):
    """De PDF kon na alle pogingen niet worden opgehaald."""


@dataclass(frozen=True)
class Config:
    url: str
    token: str
    printer: str
    ha_url: str
    ha_token: str
    ha_notify: str
    papier_op_trefwoorden: tuple[str, ...]
    log: Path
    bewaak_seconden: int
    productielijst_opties: tuple[str, ...] = ("media=iso_a4_210x297mm",)


@dataclass(frozen=True)
class OpgehaaldePdf:
    inhoud: bytes
    aantal: int
    papier: str = "A5"


@dataclass(frozen=True)
class PrinterStatus:
    toestand: Toestand
    details: str


def lees_env(pad: Path) -> Config:
    """Lees ``SLEUTEL=waarde``-regels; ontbrekende verplichte sleutel geeft ``ConfigFout``."""
    if not pad.is_file():
        raise ConfigFout(f"Het env-bestand {pad} bestaat niet.")
    if pad.stat().st_mode & (stat.S_IRGRP | stat.S_IROTH):
        logger.warning("Het env-bestand %s is leesbaar voor anderen; zet de rechten op 600.", pad)
    waarden = dict(DEFAULTS)
    for regel in pad.read_text(encoding="utf-8").splitlines():
        regel = regel.strip()
        if not regel or regel.startswith("#") or "=" not in regel:
            continue
        sleutel, waarde = regel.split("=", 1)
        waarden[sleutel.strip()] = waarde.strip().strip("'\"")
    ontbrekend = [sleutel for sleutel in VERPLICHTE_SLEUTELS if not waarden.get(sleutel)]
    if ontbrekend:
        raise ConfigFout(f"In {pad} ontbreekt: {', '.join(ontbrekend)}.")
    for sleutel in ("MADEFLOW_URL", "HA_URL"):
        if not waarden[sleutel].startswith(("https://", "http://")):
            raise ConfigFout(f"{sleutel} moet met https:// of http:// beginnen.")
    try:
        bewaak_seconden = int(waarden["BEWAAK_SECONDEN"])
    except ValueError as exc:
        raise ConfigFout("BEWAAK_SECONDEN moet een geheel aantal seconden zijn.") from exc
    trefwoorden = tuple(
        woord.strip().lower()
        for woord in waarden["PAPIER_OP_TREFWOORDEN"].split(",")
        if woord.strip()
    )
    return Config(
        url=waarden["MADEFLOW_URL"].rstrip("/"),
        token=waarden["MADEFLOW_TOKEN"],
        printer=waarden["PRINTER"],
        ha_url=waarden["HA_URL"].rstrip("/"),
        ha_token=waarden["HA_TOKEN"],
        ha_notify=waarden["HA_NOTIFY"].strip("/"),
        papier_op_trefwoorden=trefwoorden,
        log=Path(waarden["LOG"]),
        bewaak_seconden=bewaak_seconden,
        productielijst_opties=tuple(
            optie.strip()
            for optie in waarden["PRODUCTIELIJST_LP_OPTIES"].split(",")
            if optie.strip()
        ),
    )


def _open(request: urllib.request.Request, timeout: int) -> Any:
    """Enige plek die het netwerk raakt; in tests gepatcht.

    De URL komt uit het root-owned env-bestand en is in ``lees_env`` op een
    http(s)-schema gecontroleerd, vandaar de S310-uitzondering.
    """
    return cast(Any, urllib.request.urlopen(request, timeout=timeout))  # noqa: S310


def _run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    """Enige plek die CUPS-commando's uitvoert; in tests gepatcht."""
    programma = shutil.which(argv[0])
    if programma is None:
        raise FileNotFoundError(f"Het commando {argv[0]} is niet gevonden; is CUPS geinstalleerd?")
    return subprocess.run(  # noqa: S603 - vaste argumenten, geen shell, geen gebruikersinvoer
        [programma, *argv[1:]], capture_output=True, text=True, check=False, timeout=60
    )


def haal_pdf_op(
    config: Config,
    datum: date | None = None,
    *,
    pauze: Callable[[float], None] = time.sleep,
    url: str | None = None,
) -> OpgehaaldePdf | None:
    """Haal de dag-PDF op: bytes plus aantal bij 200, ``None`` bij 204, anders ``OphaalFout``.

    Met ``url`` haalt dezelfde lus een andere PDF op (de productielijst).
    """
    if url is None:
        url = f"{config.url}{ENDPOINT}"
        if datum is not None:
            url = f"{url}?datum={datum.isoformat()}"
    laatste_reden = "onbekend"
    for poging in range(1, POGINGEN + 1):
        request = urllib.request.Request(  # noqa: S310 - schema gecontroleerd in lees_env
            url,
            headers={
                "Authorization": f"PakbonPrintAgent {config.token}",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with _open(request, OPHAAL_TIMEOUT) as antwoord:
                status = antwoord.status
                inhoud = antwoord.read()
                aantal = int(antwoord.headers.get("X-Pakbon-Aantal", "0") or 0)
                papier = str(antwoord.headers.get("X-Packbon-Paper", "A5") or "A5").upper()
        except urllib.error.HTTPError as exc:
            laatste_reden = f"HTTP {exc.code}"
            status = exc.code
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            laatste_reden = f"geen verbinding ({exc.__class__.__name__})"
            status = 0
        else:
            if status == 200 and inhoud.startswith(b"%PDF"):
                return OpgehaaldePdf(inhoud=inhoud, aantal=aantal, papier=papier)
            if status == 204:
                return None
            laatste_reden = f"HTTP {status}"
        logger.warning("Ophalen poging %s van %s mislukt: %s", poging, POGINGEN, laatste_reden)
        if poging < POGINGEN:
            pauze(PAUZE_SECONDEN)
    raise OphaalFout(laatste_reden)


def lees_printerstatus(config: Config, *, uitvoer: str | None = None) -> PrinterStatus:
    """Lees ``lpstat -l -p <queue>`` en herken papier-op (trefwoorden) of storing."""
    if uitvoer is None:
        try:
            uitvoer = _run(["lpstat", "-l", "-p", config.printer]).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            return PrinterStatus("storing", f"lpstat mislukt: {exc}")
    tekst = uitvoer.lower()
    details = " ".join(regel.strip() for regel in uitvoer.splitlines() if "alert" in regel.lower())
    if any(woord in tekst for woord in config.papier_op_trefwoorden):
        return PrinterStatus("papier_op", details)
    if any(woord in tekst for woord in STORING_TREFWOORDEN):
        return PrinterStatus("storing", details)
    return PrinterStatus("schoon", details)


def stuur_naar_printer(
    config: Config, pdf_pad: Path, papier: str = "A5", *, opties: tuple[str, ...] | None = None
) -> str:
    """Stuur de PDF naar de queue op het papierformaat van de server; geef het job-id terug.

    Het formaat komt uit de header ``X-Packbon-Paper`` (de pakbon-instelling van
    de tenant); onbekend formaat valt terug op A5 met een waarschuwing. Met
    ``opties`` gaan die lp-opties mee in plaats van het papierformaat.
    """
    if opties is None:
        media = MEDIA_PER_FORMAAT.get(papier)
        if media is None:
            logger.warning("Onbekend papierformaat %s van de server; A5 gebruikt.", papier)
            media = MEDIA_PER_FORMAAT["A5"]
        opties = (media,)
    lp_opties = [deel for optie in opties for deel in ("-o", optie)]
    resultaat = _run(["lp", "-d", config.printer, *lp_opties, str(pdf_pad)])
    if resultaat.returncode != 0:
        raise RuntimeError(f"lp mislukt: {resultaat.stderr.strip() or resultaat.stdout.strip()}")
    # Uitvoer van lp: "request id is canon-pakbon-12 (1 file(s))"
    woorden = resultaat.stdout.split()
    if "is" in woorden and woorden.index("is") + 1 < len(woorden):
        return woorden[woorden.index("is") + 1]
    return resultaat.stdout.strip() or "onbekend"


JobToestand = Literal["wacht", "klaar", "afgebroken"]

# ipptool-testbestand: vraagt alleen de job-state op (Get-Job-Attributes).
IPPTOOL_JOB_TEST = """{
 OPERATION Get-Job-Attributes
 GROUP operation-attributes-tag
 ATTR charset attributes-charset utf-8
 ATTR language attributes-natural-language en
 ATTR uri job-uri $uri
 ATTR keyword requested-attributes job-state
}
"""
_JOB_STATE = re.compile(r"job-state \(enum\) = (\S+)")


def job_state_via_ipp(job_id: str) -> str | None:
    """Vraag de IPP job-state op via ``ipptool``; ``None`` als dat niet kan.

    ``lpstat`` toont geen job-state (Ubuntu 24.04, CUPS 2.4 kent ``-W successful``
    niet), ``ipptool`` wel: ``completed`` is geprint, ``aborted`` of ``canceled``
    niet. Het job-id is ``<queue>-<nummer>``; het nummer is de IPP-job-URI.
    """
    nummer = job_id.rsplit("-", 1)[-1]
    if not nummer.isdigit():
        return None
    descriptor, pad = tempfile.mkstemp(prefix="ipptool-", suffix=".test")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as bestand:
            bestand.write(IPPTOOL_JOB_TEST)
        resultaat = _run(["ipptool", "-tv", f"ipp://localhost/jobs/{nummer}", pad])
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("ipptool niet bruikbaar (%s); job-state onbekend.", exc)
        return None
    finally:
        Path(pad).unlink(missing_ok=True)
    if resultaat.returncode != 0:
        return None
    match = _JOB_STATE.search(resultaat.stdout)
    return match.group(1) if match else None


def job_toestand(config: Config, job_id: str) -> JobToestand:
    """Wacht de job nog, is hij geprint, of heeft CUPS hem afgebroken?

    Eerst ``lpstat -o`` (goedkoop, toont wat nog niet klaar is); is de job daar
    weg, dan beslist de IPP job-state via ``job_state_via_ipp``. Zonder
    bruikbare ``ipptool`` geldt de job als klaar, met een waarschuwing.
    """
    wachtrij = _run(["lpstat", "-o", config.printer])
    if wachtrij.returncode != 0:
        # cupsd even weg (herstart, upgrade): niet fail-open naar "klaar" maar
        # blijven wachten; na de time-out volgt de wachtrij-push.
        logger.warning("lpstat -o mislukt (exit %s); job geldt als wachtend.", wachtrij.returncode)
        return "wacht"
    if job_id in wachtrij.stdout:
        return "wacht"
    state = job_state_via_ipp(job_id)
    if state is None:
        logger.warning("Job-state van %s onbekend (geen ipptool); job geldt als klaar.", job_id)
        return "klaar"
    if state == "completed":
        return "klaar"
    if state in ("aborted", "canceled"):
        return "afgebroken"
    return "wacht"


def push_ha(config: Config, titel: str, bericht: str) -> bool:
    """Stuur een push naar de HA-app; zonder token of bij een fout ``False`` (nooit een exception)."""
    if not config.ha_token:
        logger.warning("HA_TOKEN ontbreekt; push niet verstuurd: %s", bericht)
        return False
    request = urllib.request.Request(  # noqa: S310 - schema gecontroleerd in lees_env
        f"{config.ha_url}/api/services/{config.ha_notify}",
        data=json.dumps({"title": titel, "message": bericht}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {config.ha_token}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with _open(request, PUSH_TIMEOUT) as antwoord:
            status = int(antwoord.status or 0)
            return 200 <= status < 300
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        logger.warning("Push naar Home Assistant mislukt (%s): %s", exc.__class__.__name__, bericht)
        return False


def bewaak_job(
    config: Config,
    job_id: str,
    aantal: int,
    *,
    al_gepusht: bool = False,
    klok: Callable[[], float] = time.monotonic,
    pauze: Callable[[float], None] = time.sleep,
) -> Uitkomst:
    """Kijk mee tot de job uit de wachtrij is; bij papier-op, storing of time-out precies een push."""
    start = klok()
    gepusht = al_gepusht
    uitkomst: Uitkomst = "wachtrij"
    while True:
        # Job uit de wachtrij = klaar, ook als de printer daarna papier-op meldt
        # (de laatste pakbon kan het laatste vel pakken). De lade-check geldt
        # alleen zolang de job nog wacht.
        toestand = job_toestand(config, job_id)
        if toestand == "klaar":
            return "klaar"
        if toestand == "afgebroken":
            push_ha(
                config,
                "Pakbonnen",
                f"Pakbonnen niet geprint: CUPS heeft de job afgebroken, {aantal} pakbonnen wachten",
            )
            return "afgebroken"
        status = lees_printerstatus(config)
        if status.toestand == "papier_op":
            uitkomst = "papier_op"
            if not gepusht:
                push_ha(config, "Pakbonnen", f"A5-lade is leeg, {aantal} pakbonnen wachten")
                gepusht = True
        elif status.toestand == "storing":
            uitkomst = "storing"
            if not gepusht:
                push_ha(config, "Pakbonnen", f"Printerstoring, {aantal} pakbonnen wachten")
                gepusht = True
        if klok() - start >= config.bewaak_seconden:
            break
        pauze(POLL_SECONDEN)
    if not gepusht:
        minuten = max(1, round(config.bewaak_seconden / 60))
        push_ha(
            config,
            "Pakbonnen",
            f"Pakbonnen staan al {minuten} minuten in de wachtrij, kijk even naar de printer",
        )
    return uitkomst


def print_ronde(config: Config, datum: date | None = None) -> int:
    """Een volledige ronde; geeft de exit-code terug en schrijft een logregel."""
    label = (datum or date.today()).isoformat()
    vooraf = lees_printerstatus(config)
    gepusht = False
    if vooraf.toestand == "papier_op":
        logger.warning("A5-lade is al leeg voor het printen: %s", vooraf.details)
    try:
        pdf = haal_pdf_op(config, datum)
    except OphaalFout as exc:
        push_ha(config, "Pakbonnen", f"Pakbonnen van {label} niet opgehaald: {exc}")
        logger.error(
            "datum=%s aantal=? job=- status=%s uitkomst=niet_opgehaald reden=%s",
            label,
            vooraf.toestand,
            exc,
        )
        return 1
    if pdf is None:
        logger.info(
            "datum=%s aantal=0 job=- status=%s uitkomst=niets_te_printen", label, vooraf.toestand
        )
        return 0
    if vooraf.toestand == "papier_op":
        push_ha(config, "Pakbonnen", f"A5-lade is leeg, {pdf.aantal} pakbonnen wachten")
        gepusht = True

    descriptor, tijdelijk = tempfile.mkstemp(prefix="pakbonnen-", suffix=".pdf")
    pdf_pad = Path(tijdelijk)
    try:
        with os.fdopen(descriptor, "wb") as bestand:
            bestand.write(pdf.inhoud)
        job_id = stuur_naar_printer(config, pdf_pad, pdf.papier)
        uitkomst = bewaak_job(config, job_id, pdf.aantal, al_gepusht=gepusht)
    except Exception as exc:
        push_ha(config, "Pakbonnen", f"Pakbonnen van {label} niet geprint: {exc}")
        logger.error(
            "datum=%s aantal=%s job=- status=%s uitkomst=printfout reden=%s",
            label,
            pdf.aantal,
            vooraf.toestand,
            exc,
        )
        return 1
    finally:
        pdf_pad.unlink(missing_ok=True)
    logger.info(
        "datum=%s aantal=%s job=%s status=%s uitkomst=%s",
        label,
        pdf.aantal,
        job_id,
        vooraf.toestand,
        uitkomst,
    )
    return 0 if uitkomst == "klaar" else 1


def productielijst_ronde(config: Config, start: date | None = None, dagen: int = 2) -> int:
    """Haal de productielijst op en print hem op A4; een logregel, geen bewaking of push."""
    eerste = start or date.today()
    label = f"{eerste.isoformat()}+{dagen}d"
    url = f"{config.url}{PRODUCTIELIJST_ENDPOINT}?start={eerste.isoformat()}&dagen={dagen}"
    try:
        pdf = haal_pdf_op(config, url=url)
    except OphaalFout as exc:
        logger.error("productielijst=%s job=- uitkomst=niet_opgehaald reden=%s", label, exc)
        return 1
    if pdf is None:
        logger.info("productielijst=%s job=- uitkomst=niets_te_bakken", label)
        return 0
    descriptor, tijdelijk = tempfile.mkstemp(prefix="productielijst-", suffix=".pdf")
    pdf_pad = Path(tijdelijk)
    try:
        with os.fdopen(descriptor, "wb") as bestand:
            bestand.write(pdf.inhoud)
        job_id = stuur_naar_printer(config, pdf_pad, opties=config.productielijst_opties)
    except Exception as exc:
        logger.error("productielijst=%s job=- uitkomst=printfout reden=%s", label, exc)
        return 1
    finally:
        pdf_pad.unlink(missing_ok=True)
    logger.info("productielijst=%s job=%s uitkomst=verstuurd", label, job_id)
    return 0


def _zet_logging_op(config: Config) -> None:
    formaat = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    handlers: list[logging.Handler] = []
    try:
        handlers.append(logging.FileHandler(config.log, encoding="utf-8"))
    except OSError as exc:
        print(f"Logbestand {config.log} niet schrijfbaar ({exc}); alleen stderr.", file=sys.stderr)
    # Stderr alleen interactief of zonder logbestand: cron stuurt stderr naar
    # hetzelfde bestand en dan stond elke regel er dubbel in (eerste ronde 19 sep).
    if not handlers or sys.stderr.isatty():
        handlers.append(logging.StreamHandler(sys.stderr))
    for handler in handlers:
        handler.setFormatter(formaat)
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MadeFlow pakbon-print-agent")
    parser.add_argument(
        "--env", type=Path, default=DEFAULT_ENV_PAD, help="pad naar het env-bestand"
    )
    acties = parser.add_subparsers(dest="actie", required=True)
    printen = acties.add_parser("print", help="haal de pakbonnen van de dag op en print ze")
    printen.add_argument(
        "--datum", type=date.fromisoformat, default=None, help="YYYY-MM-DD, standaard vandaag"
    )
    lijst = acties.add_parser("productielijst", help="haal de productielijst op en print hem")
    lijst.add_argument(
        "--start", type=date.fromisoformat, default=None, help="YYYY-MM-DD, standaard vandaag"
    )
    lijst.add_argument("--dagen", type=int, default=2, help="aantal dagen op het vel (1 t/m 3)")
    args = parser.parse_args(argv)
    try:
        config = lees_env(args.env)
    except ConfigFout as exc:
        print(f"Configfout: {exc}", file=sys.stderr)
        return 2
    _zet_logging_op(config)
    if args.actie == "productielijst":
        try:
            return productielijst_ronde(config, args.start, args.dagen)
        except Exception as exc:  # vangnet: altijd een logregel, nooit een kale traceback
            logger.exception("productielijst uitkomst=onverwachte_fout reden=%s", exc)
            return 1
    try:
        return print_ronde(config, args.datum)
    except Exception as exc:  # vangnet: altijd een logregel en een push, nooit een kale traceback
        logger.exception(
            "datum=%s uitkomst=onverwachte_fout reden=%s", args.datum or "vandaag", exc
        )
        push_ha(
            config,
            "Pakbonnen",
            f"Pakbonnen niet geprint: onverwachte fout ({exc.__class__.__name__})",
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
