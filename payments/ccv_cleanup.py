"""Opruimen en herstel voor CCV-pinbetalingen (CCV_5).

Blijft een CCV-pin pending (kassa dicht, verbinding weg, notificatie niet aangekomen), dan
haalt de opruimtaak de uitkomst zelf bij CCV op en laat hem landen. CCV's eigen tak naast
die van Mollie (ADR-0020 regel 7): ``check_pending_payments`` roept dit alleen aan.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.core.exceptions import ImproperlyConfigured
from django.db.models import F
from django.utils import timezone

from core.logging import get_logger
from payments.models import Payment
from payments.payment_landing import DEAD_PIN_STATUSES, land_pos_verdict
from payments.payment_target import payment_tenant
from payments.pin_attempt import Verdict
from payments.pin_attempt_log import SOURCE_CLEANUP
from payments.terminal_provider_ccv import CcvTerminalProvider

logger = get_logger(__name__)

_POS_METHOD = "pointofsale"
# Zo lang mag een pin bij CCV pending blijven voor hij "niet bevestigd" wordt. De terminal
# geeft zelf op na 45 seconden zonder kaart of pincode en na 300 seconden bij een kaart die
# blijft zitten (dossiercases R1A, R1B, H1B); een kwartier is dus ruim voorbij elke gewone
# afloop, zonder dat een echte storing een uur onopgemerkt blijft. Besluit productowner 22 nov 2026.
UNCONFIRMED_AFTER = timedelta(minutes=15)
REASON_PENDING_TOO_LONG = "pending_too_long"
# Zo lang kijkt de taak nog of er geld binnenkwam op een pin die de eigenaar zonder
# zekerheid afschreef ("Niet binnen"). De helpdesk van CCV kan een onbekende transactie
# dagen later alsnog op gelukt zetten.
WRITTEN_OFF_WATCH = timedelta(days=7)


@dataclass
class CcvCleanupResult:
    """Wat één ronde deed; voor de uitvoer van het commando en de log."""

    checked: int = 0
    landed: int = 0
    skipped: int = 0
    errors: int = 0


def refresh_pending_ccv_payments(*, older_than: datetime, limit: int) -> CcvCleanupResult:
    """Lees elke hangende CCV-pin opnieuw bij CCV en laat de uitspraak landen.

    Waarheids-contract:
    - Alleen betalingen van CCV met een kenmerk, status ``pending``, aangemaakt vóór
      ``older_than``; hooguit ``limit`` per ronde. Niet bevestigde betalingen komen
      achteraan, zodat ze een ronde nooit vullen ten koste van verse pins.
    - De sleutel is altijd die van de bakkerij van de betaling. Demo-bakkerijen en
      bakkerijen zonder CCV-sleutel worden overgeslagen, zonder foutregel per ronde.
    - Regel 2: een fout of geen antwoord verandert niets aan die betaling; de rest van de
      ronde loopt door. Er wordt hier nooit iets doodverklaard.
    - Zegt CCV na ``UNCONFIRMED_AFTER`` nog steeds "pending", dan wordt de betaling niet
      bevestigd (opzij, status blijft pending) en krijgt de eigenaar een melding.
    """
    # audit: geen gebruikersactie - geplande taak; het logboek van de pinpoging legt elke overgang vast
    provider = CcvTerminalProvider()
    result = CcvCleanupResult()
    now = timezone.now()
    pending = (
        Payment.objects.filter(
            status="pending",
            method=_POS_METHOD,
            pos_provider=provider.key,
            created_at__lt=older_than,
            order__tenant__is_demo=False,
        )
        .exclude(pos_reference="")
        .exclude(order__tenant__payment_settings__ccv_api_key="")
        .select_related("order__tenant")
        .order_by(F("pos_needs_human_at").asc(nulls_first=True), "created_at")[:limit]
    )
    for payment in pending:
        result.checked += 1
        try:
            reading = provider.read(payment_tenant(payment), payment)
            verdict, detail = reading.verdict, None
            if verdict is Verdict.OPEN and payment.created_at < now - UNCONFIRMED_AFTER:
                # Geen doodverklaring: we weten het niet, dus een mens moet kijken.
                verdict, detail = Verdict.NEEDS_HUMAN, {"reason": REASON_PENDING_TOO_LONG}
            if land_pos_verdict(payment, verdict, source=SOURCE_CLEANUP, detail=detail):
                result.landed += 1
        except ImproperlyConfigured:
            result.skipped += 1
        except Exception:
            result.errors += 1
            logger.exception("ccv_cleanup_payment_failed", payment_id=payment.pk)
    _watch_written_off(provider, result, now=now, limit=limit)
    if result.checked:
        logger.info(
            "ccv_cleanup_round",
            checked=result.checked,
            landed=result.landed,
            skipped=result.skipped,
            errors=result.errors,
        )
    return result


def _watch_written_off(
    provider: CcvTerminalProvider, result: CcvCleanupResult, *, now: datetime, limit: int
) -> None:
    """Kwam er alsnog geld binnen op een pin die de eigenaar afschreef? Dan een melding.

    Waarheids-contract:
    - Alleen dode CCV-pins die "niet bevestigd" waren (de eigenaar schreef ze af zonder dat
      de uitkomst bekend was), hooguit ``WRITTEN_OFF_WATCH`` geleden. Een bewezen mislukte
      pin wordt niet nagelopen.
    - Er verandert nooit een status: alleen de uitspraak "betaald" gaat naar
      ``land_pos_verdict``, die een dode betaling laat staan en de eigenaar één keer meldt.
    - Een fout of geen antwoord verandert niets; de rest van de ronde loopt door.
    """
    # audit: geen gebruikersactie - geplande taak; er wordt alleen gelezen en gemeld
    written_off = (
        Payment.objects.filter(
            status__in=DEAD_PIN_STATUSES,
            method=_POS_METHOD,
            pos_provider=provider.key,
            pos_needs_human_at__isnull=False,
            updated_at__gte=now - WRITTEN_OFF_WATCH,
            order__tenant__is_demo=False,
        )
        .exclude(pos_reference="")
        .exclude(order__tenant__payment_settings__ccv_api_key="")
        .select_related("order__tenant")
        .order_by("-updated_at")[:limit]
    )
    for payment in written_off:
        result.checked += 1
        try:
            reading = provider.read(payment_tenant(payment), payment)
            if reading.verdict is Verdict.PAID:
                land_pos_verdict(payment, Verdict.PAID, source=SOURCE_CLEANUP)
        except ImproperlyConfigured:
            result.skipped += 1
        except Exception:
            result.errors += 1
            logger.exception("ccv_cleanup_written_off_failed", payment_id=payment.pk)
