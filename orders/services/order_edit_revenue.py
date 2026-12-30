"""De dagomzet volgt een wijziging van bestelregels, waar die wijziging ook vandaan komt.

Een bestelling die al in een dagomzet staat wordt door de nachtrun nooit opnieuw
geteld. Wijzigt iemand daarna de regels, dan moet de dagomzet mee: herberekenen
zolang hij nog niet geboekt is, anders een correctie met alleen het verschil
(``handle_order_lines_changed_for_daily_revenue``). De kassa deed dat al; de
backoffice, de klantportal en de agent-ingang niet, waardoor een verlaging na het
boeken als omzet bleef staan.

Gebruik: zet de wijziging in ``with revenue_follows_lines(order):``.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction

if TYPE_CHECKING:
    from orders.models import Order, OrderLine

_ZERO = Decimal("0.00")


def _stored_lines(order: Order) -> list[OrderLine]:
    """De regels zoals ze nu in de database staan, los van een prefetch op ``order``."""
    from orders.models import OrderLine

    return list(OrderLine.objects.filter(order=order).select_related("product"))


def line_deltas(before_lines: Sequence[OrderLine], order: Order) -> list[OrderLine]:
    """Het verschil per regel (na min voor), als onbewaarde regels met alleen dat verschil.

    Verlaagd of verwijderd geeft een negatief aantal en negatieve bedragen, verhoogd
    of nieuw positief. Een verwijderde regel komt uit de stand van vooraf. Dit is het
    contract van ``handle_order_lines_changed_for_daily_revenue``.
    """
    from orders.models import OrderLine

    before = {line.pk: line for line in before_lines}
    current = {line.pk: line for line in _stored_lines(order)}
    deltas: list[OrderLine] = []
    for pk, old in before.items():
        new = current.get(pk)
        if new is None:
            deltas.append(
                OrderLine(
                    order=order,
                    product=old.product,
                    quantity=-old.quantity,
                    unit_price=old.unit_price,
                    unit_price_incl=old.unit_price_incl,
                    total_price=-(old.total_price or _ZERO),
                    total_tax=-(old.total_tax or _ZERO),
                    tax_rate=old.tax_rate,
                    # Vrije regel: zonder deze twee landt de correctie op "Overig" (0000).
                    line_description=old.line_description,
                    ledger_category=old.ledger_category,
                )
            )
            continue
        delta_qty = new.quantity - old.quantity
        delta_excl = (new.total_price or _ZERO) - (old.total_price or _ZERO)
        delta_tax = (new.total_tax or _ZERO) - (old.total_tax or _ZERO)
        if delta_qty == 0 and delta_excl == _ZERO:
            continue
        deltas.append(
            OrderLine(
                order=order,
                product=new.product,
                quantity=delta_qty,
                unit_price=new.unit_price,
                unit_price_incl=new.unit_price_incl,
                total_price=delta_excl,
                total_tax=delta_tax,
                tax_rate=new.tax_rate,
                line_description=new.line_description,
                ledger_category=new.ledger_category,
            )
        )
    deltas.extend(new for pk, new in current.items() if pk not in before)
    return deltas


@contextmanager
def revenue_follows_lines(order: Order) -> Iterator[None]:
    """Laat de dagomzet de regelwijziging binnen dit blok volgen.

    Staat de bestelling in geen dagomzet, dan gebeurt er niets extra: de nachtrun
    telt hem later in zijn geheel. Anders is de wijziging en de bijwerking van de
    dagomzet één transactie: mislukt het ene, dan gaat het andere ook niet door.

    Niet gedekt, zie docs/features/dagomzet-robuust.md: het kind van een betaalde
    gesplitste bestelling (staat zelf in geen dagomzet, de moeder wel).
    """
    if order.daily_revenue_id is None:
        yield
        return

    from orders.services.daily_revenue_correction import (
        handle_order_lines_changed_for_daily_revenue,
    )

    before = _stored_lines(order)
    with transaction.atomic():
        yield
        deltas = line_deltas(before, order)
        if deltas:
            handle_order_lines_changed_for_daily_revenue(order, deltas)
