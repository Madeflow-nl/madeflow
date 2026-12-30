"""Geplande taken: slot per taak, uitvoeren en melden (PLAN_CELERY_BEAT COMMIT_2 en 3).

Eén slot per command met argumenten, gedeeld door de cron-route (``run_cron``) en de Beat-route
(``core.tasks.planningstaak``). Zo loopt een taak nooit dubbel, ook niet als beide routes tijdens
de overstap per ongeluk allebei aanstaan.

Redis onbereikbaar of niet ingesteld: de taak loopt door (met waarschuwing). In de cron-route
beschermt flock dan nog; in de Beat-route kan zonder Redis geen taak worden afgeleverd.
"""

from __future__ import annotations

import contextvars
import json
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from io import StringIO
from typing import cast

import redis
import sentry_sdk
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.management import call_command
from django.db import close_old_connections
from django.utils import timezone

from core import planning
from core.logging import get_logger
from core.request_id import correlation_scope

logger = get_logger(__name__)

SLOT_PREFIX = "planning:slot:"
LAATST_PREFIX = "planning:laatst:"
SINDS_SLEUTEL = "planning:sinds"
CONTROLE_SLEUTEL = "planning:controle"
#: Na deze speling bovenop de limiet geldt een gemiste run als achterstallig.
ACHTER_SPELING = 15 * 60
#: Marge bovenop de harde tijdslimiet, zodat het slot nooit eerder vervalt dan de taak stopt.
SLOT_MARGE = 60
#: Zoveel tekens van de uitvoer van een command gaan mee in de logregel.
UITVOER_MAX = 4000


def _redis() -> redis.Redis | None:
    url: str = getattr(settings, "CELERY_BROKER_URL", "") or ""
    if not url:
        return None
    return redis.Redis.from_url(url, socket_connect_timeout=3, socket_timeout=3)


def slotnaam(argv: list[str] | tuple[str, ...]) -> str:
    """Slotnaam voor een command met argumenten; gelijk aan ``Taak.slot`` en de wrapper."""
    return "".join(c if c.isalnum() or c in "_-" else "_" for c in " ".join(argv))


def limiet_voor(argv: list[str] | tuple[str, ...]) -> int:
    """Harde tijdslimiet (s) voor een command, zoals de wrapper hem zet."""
    command = argv[0]
    if command in planning.ALLEEN_CRON_HLW:
        return 7200
    for taak in planning.TAKEN:
        if taak.command == command:
            return taak.limiet
    return planning.LIMIET


def _geef_vrij(client: redis.Redis, sleutel: str, token: str) -> None:
    """Alleen het eigen slot vrijgeven (compare-and-delete zonder Lua)."""
    with client.pipeline() as pipe:
        try:
            pipe.watch(sleutel)  # type: ignore[no-untyped-call]
            waarde = cast("bytes | None", pipe.get(sleutel))
            if waarde is not None and waarde.decode() == token:
                pipe.multi()
                pipe.delete(sleutel)
                pipe.execute()
            else:
                pipe.unwatch()
        except redis.WatchError:
            pass


@contextmanager
def slot(naam: str, ttl: int) -> Iterator[bool]:
    """Neem het slot ``naam`` voor ``ttl`` seconden; ``True`` = genomen of geen Redis.

    ``False`` = een andere run houdt het slot vast; de aanroeper slaat deze run over.
    """
    client = _redis()
    if client is None:
        yield True
        return
    sleutel = f"{SLOT_PREFIX}{naam}"
    token = uuid.uuid4().hex
    try:
        genomen = bool(client.set(sleutel, token, nx=True, ex=ttl))
    except redis.RedisError:
        logger.warning("planning_slot_zonder_redis", taak=naam)
        yield True
        return
    if not genomen:
        yield False
        return
    try:
        yield True
    finally:
        try:
            _geef_vrij(client, sleutel, token)
        except redis.RedisError:
            logger.warning("planning_slot_vrijgeven_mislukt", taak=naam)


def ruim_slot_op(naam: str) -> None:
    """Haal het slot van een gedode taak weg (hoofdproces van de worker, stap 9 op test).

    Het gedode kind gaf zijn slot niet vrij; zonder opruimen slaat een kwartiertaak dan tot de TTL
    (limiet + marge) elke run stil over. Alleen aanroepen voor een taak die zelf liep: het
    hoofdproces kent de token niet, dus dit haalt het slot weg ongeacht de houder.
    """
    # audit: geen gebruikersactie - systeem ruimt het Redis-slot van een gedode planningstaak op
    client = _redis()
    if client is None:
        return
    try:
        client.delete(f"{SLOT_PREFIX}{naam}")
    except redis.RedisError:
        logger.warning("planning_slot_opruimen_mislukt", taak=naam)


def meld_afgebroken(argv: list[str], reden: str, *, rc: int | None = None) -> int:
    """Meld een taak die niet netjes eindigde: ERROR-log, Sentry en platformmail.

    Bij ``generate_invoices`` eerst de achterstandstoets per tenant (melding in de backoffice);
    ging die al uit, dan geen tweede mail. Geeft het aantal tenants met achterstand terug.
    Mag zelf nooit crashen en maakt, mailt of betaalt niets buiten de melding.
    """
    taak = " ".join(argv)
    code = f" rc={rc}" if rc is not None else ""
    logger.error("cron_afgebroken", taak=taak, rc=rc, reden=reden)
    try:
        sentry_sdk.capture_message(f"Cron afgebroken: {taak}{code} ({reden})", level="error")
    except Exception:  # noqa: BLE001 - de melding zelf mag niet crashen
        logger.exception("cron_afgebroken_sentry_mislukt")

    from orders.services.factuurrun_bewaking import meld_achterstand, stuur_platformmail

    gevonden: list[object] = []
    if argv and argv[0] == "generate_invoices":
        try:
            gevonden = list(meld_achterstand(f"De factuurrun stopte voortijdig ({reden})."))
        except Exception:  # noqa: BLE001
            logger.exception("factuurrun_toets_mislukt")
    if not gevonden:
        # Bij een achterstand ging er al een mail met de details uit.
        try:
            stuur_platformmail(
                f"[MadeFlow] Cron afgebroken: {taak}",
                [
                    (
                        f"{taak} eindigde met rc={rc} ({reden})."
                        if rc is not None
                        else f"{taak} stopte voortijdig ({reden})."
                    )
                ],
            )
        except Exception:  # noqa: BLE001
            logger.exception("cron_afgebroken_mail_mislukt")
    return len(gevonden)


def voer_planningstaak_uit(naam: str, *, herhaald: bool = False) -> str:
    """Draai de taak ``naam`` uit de takenlijst; ``KeyError`` voor alles wat er niet in staat.

    Draait in een kopie van de contextvars en een eigen Sentry-scope, zodat de tenant, het
    correlation-id en de tags van deze taak niet doorlekken naar de volgende taak in hetzelfde
    workerproces. Geeft ``klaar`` of ``overgeslagen``; een fout wordt gemeld en opnieuw opgegooid.
    """
    taak = planning.taak(naam)
    if herhaald:
        # Redis leverde het bericht opnieuw af: de vorige run werd afgebroken zonder bevestiging
        # (deploy of gecrasht hoofdproces, na de visibility-timeout). Nooit stil herhalen: melden,
        # en een geldtaak niet opnieuw draaien (kans op dubbel); de volgende planning vangt hem op.
        argv = [taak.command, *taak.args]
        logger.warning("CRON_HERHAALD", taak=taak.regel, geld=taak.geld)
        if taak.geld:
            meld_afgebroken(argv, "opnieuw afgeleverd na een afgebroken run; niet herhaald")
            return "niet herhaald"
    return contextvars.copy_context().run(_draai, taak)


def te_laat(taak: planning.Taak, nu: datetime) -> bool:
    """``True`` als er in de laatste ``INHAAL_MARGE`` geen geplande tijd van deze taak viel.

    Na een herstart haalt Beat een gemiste run één keer in. Voor taken met ``inhalen=False``
    (bijv. de bakdagherinnering van 18:00) is een run uren later fout, dus die slaat over.
    """
    schema = planning.crontab_voor(taak)
    nu = _beat_klok(schema, nu)
    schema.nowfun = lambda: nu  # type: ignore[attr-defined]
    vanaf = nu - timedelta(seconds=planning.INHAAL_MARGE)
    return not schema.is_due(vanaf).is_due  # type: ignore[attr-defined]


def _beat_klok(schema: object, moment: datetime) -> datetime:
    """Zet een tijdstip in de tijdzone waarin Beat zelf rekent (``app.now()``).

    Celery leest de uren van een crontab in de tijdzone van het meegegeven tijdstip. Beat geeft
    zijn eigen klok mee (``CELERY_TIMEZONE``), de worker ``timezone.now()`` (UTC). Zonder deze
    omzetting rekenen controle en inhalen met een andere klok dan Beat (koude blik 26 dec 2026).
    """
    return moment.astimezone(schema.tz)  # type: ignore[attr-defined]


def _draai(taak: planning.Taak) -> str:
    argv = [taak.command, *taak.args]
    if not taak.inhalen and te_laat(taak, timezone.now()):
        # Niet noteren: een overgeslagen herinnering moet in de planningscontrole opvallen.
        logger.warning("CRON_TE_LAAT", taak=taak.regel)
        return "te laat"
    close_old_connections()
    try:
        with (
            sentry_sdk.isolation_scope(),
            slot(taak.slot, taak.limiet + SLOT_MARGE) as genomen,
        ):
            if not genomen:
                logger.info("CRON_OVERGESLAGEN", taak=taak.regel)
                return "overgeslagen"
            with correlation_scope("cron"):
                _draai_command(taak, argv)
            return "klaar"
    finally:
        close_old_connections()


def _draai_command(taak: planning.Taak, argv: list[str]) -> None:
    uitvoer = StringIO()
    begin = time.monotonic()
    logger.info("planning_start", taak=taak.regel)
    try:
        call_command(*argv, stdout=uitvoer, stderr=uitvoer)
    except SoftTimeLimitExceeded:
        logger.error("CRON_TIJDSLIMIET", taak=taak.regel, limiet=taak.limiet)
        meld_afgebroken(argv, "tijdslimiet")
        raise
    except Exception as exc:
        meld_afgebroken(argv, f"fout: {type(exc).__name__}")
        raise
    finally:
        tekst = uitvoer.getvalue()
        if tekst:
            logger.info("planning_uitvoer", taak=taak.regel, uitvoer=tekst[-UITVOER_MAX:])
    duur = round(time.monotonic() - begin, 1)
    logger.info("planning_klaar", taak=taak.regel, duur=duur)
    noteer_gelopen(taak, duur)


def noteer_gelopen(taak: planning.Taak, duur: float) -> None:
    """Zet tijd en duur van de laatste geslaagde run in Redis (voor de planningscontrole)."""
    client = _redis()
    if client is None:
        return
    waarde = json.dumps({"tijd": timezone.now().timestamp(), "duur": duur})
    try:
        client.set(f"{LAATST_PREFIX}{taak.naam}", waarde, ex=400 * 86400)
    except redis.RedisError:
        logger.warning("planning_noteren_mislukt", taak=taak.naam)


def noteer_cron_run(argv: list[str]) -> None:
    """Noteer een geslaagde cron-run voor elke taak in de lijst met dit command en deze argumenten."""
    regel = " ".join(argv)
    for taak in planning.TAKEN:
        if taak.regel == regel:
            noteer_gelopen(taak, 0.0)


def _achter(taak: planning.Taak, laatst: datetime, nu: datetime) -> bool:
    schema = planning.crontab_voor(taak)
    nu = _beat_klok(schema, nu)
    schema.nowfun = lambda: nu  # type: ignore[attr-defined]
    over: timedelta = schema.remaining_estimate(_beat_klok(schema, laatst))  # type: ignore[attr-defined]
    return -over.total_seconds() > taak.limiet + ACHTER_SPELING


def achterstallig(profiel: str, nu: datetime) -> list[str]:
    """Taken van dit profiel waarvan een geplande run ruim voorbij is zonder geslaagde run.

    Zonder eerdere run telt het moment waarop de controle voor het eerst liep (``planning:sinds``).
    """
    client = _redis()
    if client is None:
        return []
    client.set(SINDS_SLEUTEL, str(nu.timestamp()), nx=True)
    sinds = datetime.fromtimestamp(float(cast(bytes, client.get(SINDS_SLEUTEL))), tz=nu.tzinfo)
    uit = []
    for taak in planning.taken_voor(profiel):
        ruw = cast("bytes | None", client.get(f"{LAATST_PREFIX}{taak.naam}"))
        laatst = datetime.fromtimestamp(json.loads(ruw)["tijd"], tz=nu.tzinfo) if ruw else sinds
        if _achter(taak, laatst, nu):
            uit.append(taak.naam)
    return uit


def schrijf_controle(profiel: str, nu: datetime) -> dict[str, object]:
    """Draai de controle en zet de uitkomst in Redis; de kwartiercontrole leest die sleutel.

    Is de sleutel oud of weg, dan plant Beat niet meer (of draait de worker niet): ook dat meldt
    de kwartiercontrole.
    """
    uitkomst: dict[str, object] = {
        "tijd": int(nu.timestamp()),
        "profiel": profiel,
        "achterstallig": achterstallig(profiel, nu),
    }
    client = _redis()
    if client is not None:
        client.set(CONTROLE_SLEUTEL, json.dumps(uitkomst), ex=7 * 86400)
    return uitkomst
