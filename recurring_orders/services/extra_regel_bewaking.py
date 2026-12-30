"""Orderregels die buiten de kaart veranderen: de eenmalige extra's volgen mee.

Een extra in een klaarstaande bestelling onthoudt zijn orderregel
(`ScheduleExtraLine.consumed_order_line`). Haalt de klant (Mijn bestellingen) of de
balie die regel weg of verlaagt hem, dan telde de extra nog volledig mee: Wijzig
maakte er een brood te veel van, en Sla over en Pauzeer schoven hem opnieuw mee
naar de week erna (koude blik ronde 4, bevinding 1). Deze module laat de extra's
de regel volgen. Een verlaging gaat eerst van het eenmalige deel af, nieuwste
extra eerst: wie een samengevoegde regel verlaagt, laat in de regel de extra
vallen, niet de vaste bestelling.

De eigen services (`extra_in_order`, `levering_wijzig`) passen extra en regel zelf
samen aan; die lopen in `eigen_regelwijziging()` en deze bewaking kijkt dan niet mee.
Aangeroepen vanuit `recurring_orders.signals`.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from recurring_orders.models import ScheduleExtraLine

_STIL: ContextVar[bool] = ContextVar("extra_regel_bewaking_stil", default=False)


@contextmanager
def eigen_regelwijziging() -> Iterator[None]:
    """Blok waarin onze eigen services regel en extra samen bijwerken."""
    token = _STIL.set(True)
    try:
        yield
    finally:
        _STIL.reset(token)


def _gekoppelde_extras(regel_id: int) -> QuerySet[ScheduleExtraLine]:
    from recurring_orders.models import ScheduleExtraLine

    # tenant-unscoped: gefilterd op één orderregel-pk; die hoort bij precies één tenant.
    return ScheduleExtraLine.objects.filter(consumed_order_line_id=regel_id).select_related(
        "schedule__tenant", "schedule__customer", "consumed_order"
    )


def regel_verlaagd(regel_id: int, oud: int, nieuw: int) -> None:
    """Een orderregel ging van `oud` naar `nieuw` stuks buiten onze services om.

    Contract: het verschil gaat eerst van de gekoppelde extra's af, nieuwste eerst.
    Een extra die op 0 uitkomt wordt losgemaakt (telt niet meer mee, schuift niet
    mee), een deels geraakte extra krijgt het lagere aantal. Wat na de extra's
    overblijft ging van het vaste deel af. Logt per geraakte extra.
    """
    if _STIL.get() or nieuw >= oud:
        return
    rest = oud - nieuw
    for extra in _gekoppelde_extras(regel_id).order_by("-id"):
        if rest <= 0:
            break
        eraf = min(extra.quantity, rest)
        rest -= eraf
        if eraf >= extra.quantity:
            _maak_los(extra)
            continue
        extra.quantity -= eraf
        extra.save(update_fields=["quantity"])
        log_extra_gevolgd(extra, "recurring_extra_reduced_by_order_edit", eraf)


def regel_verwijderd(regel_id: int) -> None:
    """Een orderregel verdwijnt buiten onze services om: zijn extra's gaan los."""
    if _STIL.get():
        return
    from recurring_orders.models import ScheduleExtraLine

    # Eerst een kale bestaanscheck: dit draait voor élke verwijderde orderregel, en de
    # volle query (select_related op tenant, klant en order) kost alleen al ~7 ms om op
    # te bouwen. Bijna nooit hangt er een extra aan de regel.
    # tenant-unscoped: gefilterd op één orderregel-pk; die hoort bij precies één tenant.
    if not ScheduleExtraLine.objects.filter(consumed_order_line_id=regel_id).exists():
        return
    for extra in _gekoppelde_extras(regel_id):
        _maak_los(extra)


def _maak_los(extra: ScheduleExtraLine) -> None:
    """De extra zit niet meer in de bestelling; verbruikt blijft hij (historiek)."""
    log_extra_gevolgd(extra, "recurring_extra_removed_by_order_edit", extra.quantity)
    extra.consumed_order = None
    extra.consumed_order_line = None
    extra.save(update_fields=["consumed_order", "consumed_order_line"])


def log_extra_gevolgd(extra: ScheduleExtraLine, action: str, eraf: int) -> None:
    """Activity-log: de extra volgde een regelwijziging buiten de kaart om (systeemactie)."""
    from recurring_orders.services.extra_lines import log_extra_activity

    order = extra.consumed_order
    log_extra_activity(
        extra.schedule,
        extra,
        None,
        action,
        details={"eraf": eraf, "order_number": (order.order_number or "") if order else ""},
    )
