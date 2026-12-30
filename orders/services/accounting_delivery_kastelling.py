"""Een kastelling versturen vanaf de boekingenlijst (PLAN_KASLADES 6c, keuze eigenaar 1a).

Dezelfde poging als bij de dagomzet (``accounting_delivery``): onder het slot vastleggen en
"gestart" schrijven, buiten de transactie opzoeken en pas daarna boeken, dan de afloop. Zelfde
pogingenrijen, dezelfde rem en dezelfde regel dat "onbekend" pas na een geslaagd opzoeken
verdwijnt. Anders dan bij de dagomzet: geen statusvelden op een rij, de staat staat alleen in
de pogingen; en een telling verandert nooit, dus er is nooit een correctie.

Het pakket boekt een telling met ``build_cash_count_booking``, ``find_cash_count_booking`` en
``post_cash_count_booking``, en zegt met ``cash_count_setup_missing`` wat er aan de inrichting
ontbreekt. Een pakket zonder die functies boekt (nog) geen tellingen.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from django.db import transaction

from core.exceptions import AccountingSyncError
from orders.models import AccountingDelivery
from orders.services import accounting_entries as entries
from orders.services.accounting_delivery import DeliveryResult, _Outcome, _send
from orders.services.accounting_delivery_state import (
    ARRIVED,
    BUSY,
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
)
from orders.services.accounting_entries_kastelling import (
    kastelling_entries,
    record_kastelling_entry,
)

if TYPE_CHECKING:
    from orders.models import AccountingConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _CashCountDoor:
    """Laat ``_send`` van de dagomzet de telling-functies van het pakket gebruiken."""

    provider: Any

    def find_list_booking(self, config: Any, booking: Any) -> Any:
        return self.provider.find_cash_count_booking(config, booking)

    def post_list_booking(self, config: Any, booking: Any) -> Any:
        return self.provider.post_cash_count_booking(config, booking)


def books_tellingen(config: AccountingConfig | None) -> bool:
    """Boekt deze koppeling tellingen? Los van hoe de dagomzet gaat (PLAN_MONEYBIRD_KASTELLINGEN).

    Zonder ingangsdatum van de lijst valt elke telling buiten bereik (``_in_scope``).
    """
    from orders.services.providers.registry import cash_count_provider_for

    if config is None or config.list_from is None:
        return False
    try:
        provider = cash_count_provider_for(config)
    except AccountingSyncError:
        return False
    return books_cash_counts(provider)


def books_cash_counts(provider: Any) -> bool:
    return all(
        hasattr(provider, name)
        for name in (
            "build_cash_count_booking",
            "find_cash_count_booking",
            "post_cash_count_booking",
            "cash_count_setup_missing",
        )
    )


def _start(
    telling: Any, config: AccountingConfig, provider: Any, origin: str, actor: Any
) -> DeliveryResult | tuple[AccountingDelivery, Any]:
    from kassa.models import Kastelling

    with transaction.atomic():
        locked = (
            Kastelling.objects.select_for_update()
            .filter(pk=telling.pk, tenant_id=telling.tenant_id)
            .first()
        )
        if locked is None:
            return DeliveryResult(NOT_STARTED, "de telling bestaat niet meer")
        recorded = record_kastelling_entry(locked)
        if recorded.outcome == entries.OUT_OF_SCOPE:
            return DeliveryResult(OUT_OF_SCOPE)
        entry = recorded.entry
        if entry is None:
            return DeliveryResult(NOT_STARTED, recorded.reason or "geen regel")
        state = entry_state(entry)
        if state == ARRIVED:
            return DeliveryResult(ARRIVED)
        if state == STARTED:
            return DeliveryResult(BUSY, "er loopt al een poging")
        if state == SELF_BOOKED:
            return DeliveryResult(SELF_BOOKED, "de bakker boekt deze telling zelf")
        if not books_cash_counts(provider):
            return DeliveryResult(NOT_STARTED, "dit pakket boekt nog geen kastellingen")
        missing = provider.cash_count_setup_missing(config)
        if missing:
            return DeliveryResult(NOT_STARTED, " ".join(missing))
        try:
            booking = provider.build_cash_count_booking(config, entry)
        except AccountingSyncError as exc:
            return DeliveryResult(NOT_STARTED, str(exc))
        if brake_on(locked.tenant_id, config.provider, booking.administration):
            return DeliveryResult(
                NOT_STARTED,
                "de rem staat erop: drie weigeringen door het pakket in het laatste uur",
                stop_run=True,
            )
        started = AccountingDelivery.objects.create(
            tenant_id=locked.tenant_id,
            entry=entry,
            provider=config.provider,
            administration=booking.administration,
            journal=booking.journal,
            state=STARTED,
            booking=booking_snapshot(booking),
            origin=origin,
            actor=actor,
        )
        return started, booking


def _finish(started: AccountingDelivery, outcome: _Outcome, actor: Any) -> DeliveryResult:
    with transaction.atomic():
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
    stop = outcome.reason_code == "access_denied" or outcome.rate_limited
    return DeliveryResult(outcome.state, outcome.reason, stop)


def deliver_kastelling(
    telling: Any, config: AccountingConfig, provider: Any, *, origin: str, actor: Any = None
) -> DeliveryResult:
    """Eén verzendpoging voor deze telling, vanaf haar boekingsregel."""
    # audit: de pogingentabel is het logboek; elke stap is een rij met herkomst en wie
    begun = _start(telling, config, provider, origin, actor)
    if isinstance(begun, DeliveryResult):
        return begun
    started, booking = begun
    outcome = _send(_CashCountDoor(provider), config, booking)
    return _finish(started, outcome, actor)


def tellingen_te_versturen(config: AccountingConfig, *, include_refused: bool) -> list[Any]:
    """De tellingen die nog naar het pakket moeten, oudste eerst.

    Vanaf ``tellingen_vanaf`` en de ingangsdatum van de lijst (net als ``_in_scope``): zonder regel
    of zonder poging, "mislukt" of "onbekend", en alleen als de aanroeper het zegt ook de
    weigeringen. Aangekomen en "zelf boeken" niet.
    """
    from kassa.models import Kastelling

    if config.list_from is None:
        return []
    wanted = {"", FAILED, UNKNOWN} | ({REFUSED} if include_refused else set())
    todo = []
    for telling in Kastelling.objects.filter(
        tenant_id=config.tenant_id,
        geteld_op__gte=config.tellingen_vanaf,
        geteld_op__date__gte=config.list_from,
    ).order_by("geteld_op", "pk"):
        entry = kastelling_entries(config.tenant_id, telling.pk).first()
        if entry is None or entry_state(entry) in wanted:
            todo.append(telling)
    return todo


def deliver_kastellingen(config: AccountingConfig, *, origin: str = "night_run") -> dict[str, int]:
    """De nachtrun voor tellingen (keuze eigenaar 2a: 's nachts, met de dagomzet)."""
    from orders.services.providers.registry import cash_count_provider_for

    counts = {"arrived": 0, "not_arrived": 0}
    if not books_tellingen(config):
        return counts
    provider = cash_count_provider_for(config)
    for telling in tellingen_te_versturen(config, include_refused=False):
        try:
            result = deliver_kastelling(telling, config, provider, origin=origin)
        except Exception:
            logger.exception("accounting_cash_count_unexpected", extra={"telling": telling.pk})
            continue
        if result.outcome == ARRIVED:
            counts["arrived"] += 1
        elif result.outcome in (REFUSED, FAILED, UNKNOWN):
            counts["not_arrived"] += 1
        if result.stop_run:
            break
    return counts


_STATE_NAMES = {FAILED: "mislukt", UNKNOWN: "onbekend", REFUSED: "geweigerd"}


def kastelling_lines(config: AccountingConfig) -> list[str]:
    """Wat er over tellingen te melden is in het nachtverslag (PLAN_KASLADES 6g); leeg = niets."""
    from orders.services.providers.registry import cash_count_provider_for

    if not books_tellingen(config):
        return []
    provider: Any = cash_count_provider_for(config)
    todo = tellingen_te_versturen(config, include_refused=True)
    if not todo:
        return []
    missing = provider.cash_count_setup_missing(config)
    if missing:
        return [f"{len(todo)} kastellingen wachten: de inrichting is niet af ({missing[0]})"]
    lines = []
    for telling in todo:
        entry = kastelling_entries(config.tenant_id, telling.pk).first()
        state = entry_state(entry) if entry else ""
        if state in _STATE_NAMES and entry is not None:
            rows = sorted(entry.deliveries.all(), key=lambda r: (r.created_at, r.pk))
            reason = str(rows[-1].reason)[:200] if rows else ""
            lines.append(
                f"Kastelling {telling.pk} is niet aangekomen ({_STATE_NAMES[state]}): {reason}"
            )
    return lines
