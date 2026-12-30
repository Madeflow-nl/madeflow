"""Opruimen en herstel voor Pin Vandaag-pinbetalingen (PV_6b).

Pin Vandaag stuurt zijn callback één keer, zonder herhaling. Gaat die verloren (kassa dicht,
verbinding weg), dan haalt deze taak de uitkomst zelf op en laat hem landen. Pin Vandaag's
eigen tak naast die van Mollie en CCV (ADR-0020 regel 7): ``check_pending_payments`` roept
dit alleen aan.

Twee soorten hangende pins:
- met kenmerk: status lezen en laten landen; na ``UNCONFIRMED_AFTER`` nog lopend = "niet
  bevestigd" (een mens kijkt);
- onzeker gestart, zonder kenmerk (ook opzijgezet): navragen of de opdracht als laatste
  transactie op de terminal staat; zo ja adopteren en laten landen. Niet gevonden en na
  ``UNCONFIRMED_AFTER`` nog steeds onbekend: "niet bevestigd", zodat de eigenaar hem in
  MadeFlow ziet en afhandelt (Pin Vandaag kan niet zoeken op onze referentie; in PinPortal
  ziet de eigenaar of het geld binnenkwam).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.core.exceptions import ImproperlyConfigured
from django.db.models import F, Q
from django.utils import timezone

from core.logging import get_logger
from payments.models import MollieTerminal, Payment
from payments.payment_landing import land_pos_verdict
from payments.payment_target import payment_tenant
from payments.pin_attempt import DEAD, MONEY_COMMITTED, Verdict
from payments.pin_attempt_log import SOURCE_CLEANUP
from payments.pinvandaag_client import client_for_tenant
from payments.services_terminal_intent import store_pos_submission
from payments.terminal_provider_pinvandaag import PinVandaagTerminalProvider

logger = get_logger(__name__)

_POS_METHOD = "pointofsale"
# Zelfde grens als bij CCV: een gewone pin is na een kwartier allang afgelopen (de terminal
# geeft zelf op na 45 seconden zonder kaart), zonder dat een storing een uur onopgemerkt blijft.
UNCONFIRMED_AFTER = timedelta(minutes=15)
REASON_PENDING_TOO_LONG = "pending_too_long"
REASON_NOT_FOUND_ON_TERMINAL = "not_found_on_terminal"


@dataclass
class PinVandaagCleanupResult:
    """Wat één ronde deed; voor de uitvoer van het commando en de log."""

    checked: int = 0
    landed: int = 0
    adopted: int = 0
    skipped: int = 0
    errors: int = 0


def _with_key() -> Q:
    return ~Q(order__tenant__payment_settings__pinvandaag_api_key="")


def refresh_pending_pinvandaag_payments(
    *, older_than: datetime, limit: int
) -> PinVandaagCleanupResult:
    """Lees elke hangende Pin Vandaag-pin opnieuw en laat de uitspraak landen.

    Waarheids-contract:
    - Alleen pins van Pin Vandaag, status ``pending``, aangemaakt vóór ``older_than``;
      hooguit ``limit`` per soort per ronde. Niet bevestigde pins komen achteraan.
    - De sleutel is altijd die van de bakkerij van de betaling. Demo-bakkerijen, bakkerijen
      zonder sleutel en een dicht slot worden overgeslagen, zonder foutregel per ronde.
    - Regel 2: een fout of geen antwoord verandert niets aan die betaling; de rest van de
      ronde loopt door. Er wordt hier nooit iets doodverklaard op tijd alleen.
    - Bij een CCV-terminal ververst Pin Vandaag de status hooguit eens per 30 seconden; een
      ronde leest elke pin één keer.
    """
    # audit: geen gebruikersactie - geplande taak; het logboek van de pinpoging legt elke overgang vast
    provider = PinVandaagTerminalProvider()
    result = PinVandaagCleanupResult()
    now = timezone.now()
    pending = (
        Payment.objects.filter(
            status="pending",
            method=_POS_METHOD,
            pos_provider=provider.key,
            created_at__lt=older_than,
            order__tenant__is_demo=False,
        )
        .filter(_with_key())
        .exclude(pos_reference="")
        .select_related("order__tenant")
        .order_by(F("pos_needs_human_at").asc(nulls_first=True), "created_at")[:limit]
    )
    for payment in pending:
        result.checked += 1
        try:
            reading = provider.read(payment_tenant(payment), payment)
            verdict, detail = reading.verdict, None
            if verdict is Verdict.OPEN and payment.created_at < now - UNCONFIRMED_AFTER:
                verdict, detail = Verdict.NEEDS_HUMAN, {"reason": REASON_PENDING_TOO_LONG}
            if land_pos_verdict(payment, verdict, source=SOURCE_CLEANUP, detail=detail):
                result.landed += 1
        except ImproperlyConfigured:
            result.skipped += 1
        except Exception:
            result.errors += 1
            logger.exception("pinvandaag_cleanup_payment_failed", payment_id=payment.pk)
    _adopt_ambiguous(provider, result, older_than=older_than, limit=limit)
    if result.checked:
        logger.info(
            "pinvandaag_cleanup_round",
            checked=result.checked,
            landed=result.landed,
            adopted=result.adopted,
            skipped=result.skipped,
            errors=result.errors,
        )
    return result


def _adopt_ambiguous(
    provider: PinVandaagTerminalProvider,
    result: PinVandaagCleanupResult,
    *,
    older_than: datetime,
    limit: int,
) -> None:
    """Staat een onzeker gestarte pin toch op de terminal? Dan adopteren en laten landen.

    Alleen onzekere pogingen (``ambiguous``, nog zonder kenmerk) op een Pin Vandaag-terminal
    van dezelfde bakkerij. Niet gevonden: niets veranderen, behalve dat een poging ouder dan
    ``UNCONFIRMED_AFTER`` "niet bevestigd" wordt (nooit dood: de status blijft ``pending``).
    """
    now = timezone.now()
    # tenant-unscoped: opruimtaak over alle bakkerijen; elke poging wordt per eigen terminal en bakkerij behandeld.
    terminals = MollieTerminal.objects.filter(provider=provider.key)
    ambiguous = (
        Payment.objects.filter(
            status="pending",
            method=_POS_METHOD,
            provider_creation_status=Payment.PROVIDER_CREATION_AMBIGUOUS,
            pos_reference="",
            created_at__lt=older_than,
            order__tenant__is_demo=False,
        )
        .filter(_with_key())
        .select_related("order__tenant")
        # Al "niet bevestigd" achteraan: verse onzekere pogingen gaan voor.
        .order_by(F("pos_needs_human_at").asc(nulls_first=True), "created_at")[:limit]
    )
    for intent in ambiguous:
        tenant = payment_tenant(intent)
        terminal = terminals.filter(
            tenant=tenant, mollie_terminal_id=str(intent.metadata.get("terminal_id") or "")
        ).first()
        if terminal is None:
            continue  # een onzekere pin van een andere aanbieder: niet van deze taak
        result.checked += 1
        try:
            resolution = provider.resolve_ambiguous(
                client_for_tenant(tenant), intent=intent, terminal=terminal
            )
            if not resolution.found:
                if intent.created_at < now - UNCONFIRMED_AFTER and land_pos_verdict(
                    intent,
                    Verdict.NEEDS_HUMAN,
                    source=SOURCE_CLEANUP,
                    detail={"reason": REASON_NOT_FOUND_ON_TERMINAL},
                ):
                    result.landed += 1
                continue
            stored = store_pos_submission(
                intent,
                resolution.provider_id,
                field=provider.reference_field,
                provider_key=provider.key,
            )
            result.adopted += 1
            if resolution.verdict in MONEY_COMMITTED or resolution.verdict in DEAD:
                if land_pos_verdict(
                    stored,
                    resolution.verdict,
                    source=SOURCE_CLEANUP,
                    detail={"reason": "adopted_from_terminal"},
                ):
                    result.landed += 1
        except ImproperlyConfigured:
            result.skipped += 1
        except Exception:
            result.errors += 1
            logger.exception("pinvandaag_cleanup_ambiguous_failed", payment_id=intent.pk)
