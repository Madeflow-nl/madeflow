"""De verzenddeur: de dagomzet versturen vanaf de boekingenlijst (ADR-0021 regel 4).

Eén poging: (1) onder het slot de regel vastleggen, de boeking opbouwen en "gestart" schrijven;
(2) buiten de transactie opzoeken; (3) gevonden: vergelijken; (4) niet gevonden: boeken;
(5) de afloop en de oude velden in één transactie. Wat verstuurd wordt komt altijd uit de regel.
Een regel telt nooit als geboekt zolang hij niet is aangekomen: dit pad kent geen "opgegeven".
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from django.db import transaction

from core.exceptions import AccountingSyncError
from orders.models import AccountingDelivery, AccountingEntry, AccountingSyncLog, DailyRevenue
from orders.services import accounting_entries as entries
from orders.services.accounting_delivery_state import (
    ARRIVED,
    BUSY,
    DECLARED,
    FAILED,
    NOT_STARTED,
    OUT_OF_SCOPE,
    REFUSED,
    SELF_BOOKED,
    STARTED,
    UNKNOWN,
    booking_snapshot,
    brake_on,
    entry_state,
    source_place,
)
from orders.services.accounting_reconnect_gap import late_self_book, waits_for_choice
from orders.services.accounting_scope import SELF_BOOKED as SELF_BOOKED_STATUS
from orders.services.accounting_scope import in_other_package
from orders.services.providers.contract import (
    DeliveryNotSent,
    DeliveryRefused,
    FoundBooking,
    ListBooking,
)

if TYPE_CHECKING:
    from orders.models import AccountingConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DeliveryResult:
    """``stop_run``: de aanroeper stopt zijn run voor deze administratie (rem of geen toegang)."""

    outcome: str
    reason: str = ""
    stop_run: bool = False


@dataclass(frozen=True)
class _Outcome:
    state: str
    reason_code: str = ""
    reason: str = ""
    reference: str = ""
    # De run stopt (niet opgeslagen): het pakket weigerde wegens te veel aanroepen.
    rate_limited: bool = False
    # Weet MadeFlow na deze poging of de boeking in het pakket staat? Nee als het opzoeken
    # zelf mislukte: dan blijft een eerdere "onbekend" staan (koude blik 6f, bevinding 1).
    looked_up: bool = True


def _set_status(row: DailyRevenue, status: str) -> None:
    """De oude velden volgen de staat van de regel; nooit via ``mark_sync_failed``."""
    if row.accounting_sync_status == status:
        return
    row.accounting_sync_status = status
    row.save(update_fields=["accounting_sync_status", "updated_at"])


def _locked_row(daily_revenue: DailyRevenue) -> DailyRevenue | None:
    return (
        DailyRevenue.objects.select_for_update()
        .filter(pk=daily_revenue.pk, tenant_id=daily_revenue.tenant_id)
        .first()
    )


def _arrived_reference(entry: AccountingEntry) -> str:
    """Het kenmerk van de boeking: wat beheer het laatst verklaarde, anders de eerste aankomst."""
    arrived = entry.deliveries.filter(state=ARRIVED)
    row = (
        arrived.filter(reason_code=DECLARED).order_by("-created_at", "-pk").first()
        or arrived.order_by("created_at", "pk").first()
    )
    return row.reference if row else ""


def _mark_arrived(row: DailyRevenue, config: AccountingConfig, reference: str) -> None:
    if row.accounting_sync_status == "synced" and row.accounting_external_id == reference:
        return
    row.mark_synced(reference, provider=config.provider)
    AccountingSyncLog.objects.create(
        daily_revenue=row, record_type="daily_revenue", status="synced", provider=config.provider
    )


def _gap_gate(config: AccountingConfig, row: DailyRevenue) -> DeliveryResult | None:
    """Een dag van tussendoor (COMMIT_6k): wacht op de bakker, of hij boekt hem zelf.

    "Zelf" geldt ook voor een dag die pas na de keuze ontstond (nachtrun 22:30; 6l, keuze 1a).
    """
    if waits_for_choice(config, row):
        return DeliveryResult(NOT_STARTED, "wacht op de keuze van de bakker (dag van tussendoor)")
    if late_self_book(config, row):
        return DeliveryResult(SELF_BOOKED, "de bakker boekt deze dag zelf (tussendoor)")
    return None


def _start(
    daily_revenue: DailyRevenue, config: AccountingConfig, provider: Any, origin: str, actor: Any
) -> DeliveryResult | tuple[AccountingDelivery, ListBooking]:
    """Stap 1, in één transactie. Geeft de rij "gestart" en de boeking, of waarom er geen poging is."""
    with transaction.atomic():
        row = _locked_row(daily_revenue)
        if row is None:
            return DeliveryResult(NOT_STARTED, "de dagomzet bestaat niet meer")
        if in_other_package(row, config):
            # Vangnet bij een pakketwissel (COMMIT_6b): deze dag staat al in een ander pakket.
            # Geen poging en geen statuswijziging, ook niet "buiten koppeling" (daarom vóór
            # het vastleggen, 6c): anders verdwijnt "geboekt" of staat hij in twee pakketten.
            return DeliveryResult(
                NOT_STARTED, f"staat al in een ander pakket ({row.accounting_provider})"
            )
        if row.accounting_sync_status == SELF_BOOKED_STATUS:
            # Ontkoppeld vóór hij geboekt was (COMMIT_6d): de bakker boekt hem zelf. Vóór het
            # vastleggen, zodat ook een nieuwe regel na een gewijzigde dag niet vertrekt.
            return DeliveryResult(SELF_BOOKED, "de bakker boekt deze dag zelf (ontkoppeld)")
        gap = _gap_gate(config, row)
        if gap is not None:
            return gap
        try:
            with transaction.atomic():
                recorded = entries.record_entry(row)
        except Exception as exc:
            logger.exception("accounting_delivery_record_failed", extra={"source": row.pk})
            return DeliveryResult(NOT_STARTED, f"vastleggen mislukt: {exc!r}")
        if recorded.outcome == entries.OUT_OF_SCOPE:
            _set_status(row, OUT_OF_SCOPE)
            return DeliveryResult(OUT_OF_SCOPE)
        entry = recorded.entry
        if recorded.outcome == entries.ERROR or entry is None:
            return DeliveryResult(NOT_STARTED, recorded.reason or "geen regel")
        state = entry_state(entry)
        if state == ARRIVED:
            _mark_arrived(row, config, _arrived_reference(entry))
            return DeliveryResult(ARRIVED)
        if state == STARTED:
            return DeliveryResult(BUSY, "er loopt al een poging")
        if state == SELF_BOOKED:
            return DeliveryResult(SELF_BOOKED, "de bakker boekt deze dag zelf (ontkoppeld)")
        _set_status(row, "pending" if state == "" else "failed")
        missing = provider.setup_missing(config)
        if missing:
            return DeliveryResult(NOT_STARTED, " ".join(missing))
        try:
            booking: ListBooking = provider.build_list_booking(config, entry)
        except AccountingSyncError as exc:
            return DeliveryResult(NOT_STARTED, str(exc))
        if booking.empty:
            _set_status(row, OUT_OF_SCOPE)
            return DeliveryResult(OUT_OF_SCOPE)
        place = source_place(row.tenant_id, row.pk)
        if place is not None and place != (booking.administration, booking.journal):
            return DeliveryResult(
                NOT_STARTED,
                "eerdere poging ging naar een andere administratie of een ander dagboek",
            )
        if brake_on(row.tenant_id, config.provider, booking.administration):
            return DeliveryResult(
                NOT_STARTED,
                "de rem staat erop: drie weigeringen door het pakket in het laatste uur",
                stop_run=True,
            )
        started = AccountingDelivery.objects.create(
            tenant_id=row.tenant_id,
            entry=entry,
            provider=config.provider,
            administration=booking.administration,
            journal=booking.journal,
            state=STARTED,
            booking=booking_snapshot(booking),
            origin=origin,
            actor=actor,
        )
        _set_status(row, "pending")
        return started, booking


def _compare(booking: ListBooking, found: FoundBooking) -> _Outcome:
    """Stap 3: staat er in het pakket wat de regel zegt?"""
    if found.booking_date == booking.booking_date and found.amounts == booking.amounts:
        return _Outcome(ARRIVED, reference=found.reference)
    return _Outcome(
        REFUSED,
        AccountingDelivery.REASON_OTHER_CONTENT,
        f"In het pakket staat onder dit nummer een andere boeking (kenmerk {found.reference}).",
    )


def _send(provider: Any, config: AccountingConfig, booking: ListBooking) -> _Outcome:
    """Stap 2 tot en met 4, buiten elke transactie. Gooit nooit: elke fout is een afloop."""
    try:
        found = provider.find_list_booking(config, booking)
    except DeliveryRefused as exc:
        code = "access_denied" if exc.access_denied else "refused_by_provider"
        return _Outcome(REFUSED, code, str(exc), looked_up=False)
    except DeliveryNotSent as exc:
        return _Outcome(
            FAILED, "not_sent", str(exc), rate_limited=exc.rate_limited, looked_up=False
        )
    except Exception as exc:
        # Het opzoeken faalde: er is aantoonbaar niets verstuurd.
        return _Outcome(FAILED, "not_sent", str(exc), looked_up=False)
    if found is not None:
        return _compare(booking, found)
    try:
        reference = str(provider.post_list_booking(config, booking) or "")
    except DeliveryRefused as exc:
        if exc.access_denied:
            return _Outcome(REFUSED, "access_denied", str(exc))
        try:
            again = provider.find_list_booking(config, booking)
        except Exception:
            again = None
        if again is not None:
            return _compare(booking, again)
        return _Outcome(REFUSED, "refused_by_provider", str(exc))
    except DeliveryNotSent as exc:
        return _Outcome(FAILED, "not_sent", str(exc), rate_limited=exc.rate_limited)
    except Exception as exc:
        # Geen antwoord, of iets onverwachts tijdens het boeken: bij twijfel "onbekend".
        return _Outcome(UNKNOWN, "no_answer", str(exc))
    if not reference:
        return _Outcome(UNKNOWN, "no_answer", "het pakket gaf geen kenmerk terug")
    return _Outcome(ARRIVED, reference=reference)


def _finish(
    daily_revenue: DailyRevenue,
    config: AccountingConfig,
    started: AccountingDelivery,
    outcome: _Outcome,
    actor: Any,
) -> DeliveryResult:
    """Stap 5: de afloop en de oude velden in één transactie.

    Mislukte het opzoeken terwijl de regel "onbekend" was, dan blijft hij "onbekend" (met de
    reden van nu): alleen een geslaagd opzoeken zegt of de boeking in het pakket staat.
    """
    with transaction.atomic():
        row = _locked_row(daily_revenue)
        if not outcome.looked_up and entry_state(started.entry, before=started) == UNKNOWN:
            outcome = replace(outcome, state=UNKNOWN)
        AccountingDelivery.objects.create(
            tenant_id=started.tenant_id,
            entry=started.entry,
            provider=started.provider,
            administration=started.administration,
            journal=started.journal,
            state=outcome.state,
            reason_code=outcome.reason_code,
            reason=outcome.reason[:2000],
            reference=outcome.reference,
            started=started,
            origin=started.origin,
            actor=actor,
        )
        # Geen toegang geldt voor de hele administratie, en na een limietweigering geeft elke
        # volgende aanroep dezelfde fout: de run stopt meteen.
        stop = outcome.reason_code == "access_denied" or outcome.rate_limited
        if row is None:
            return DeliveryResult(outcome.state, outcome.reason, stop)
        # Na het schrijven opnieuw bepaald: een trage afloop na "aangekomen" verandert niets.
        if entry_state(started.entry) == ARRIVED:
            _mark_arrived(row, config, _arrived_reference(started.entry))
        else:
            _set_status(row, "failed")
            AccountingSyncLog.objects.create(
                daily_revenue=row,
                record_type="daily_revenue",
                status="failed",
                error_message=outcome.reason[:2000],
                provider=config.provider,
            )
    return DeliveryResult(outcome.state, outcome.reason, stop)


def deliver_daily_revenue(
    daily_revenue: DailyRevenue,
    config: AccountingConfig,
    provider: Any,
    *,
    origin: str,
    actor: Any = None,
) -> DeliveryResult:
    """Eén verzendpoging voor deze dagomzet of correctie, vanaf haar boekingsregel."""
    # audit: de pogingentabel is het logboek; elke stap is een rij met herkomst en wie
    begun = _start(daily_revenue, config, provider, origin, actor)
    if isinstance(begun, DeliveryResult):
        return begun
    started, booking = begun
    return _finish(daily_revenue, config, started, _send(provider, config, booking), actor)
