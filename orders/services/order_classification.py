"""Classificatie-helpers voor klant-account-overzicht.

Splitst een lijst orders in 'actief' (lopend, datum in toekomst) en 'eerdere'
(afgerond, geannuleerd, terugbetaald, betaling-mislukt, of datum verleden).

Pure functies zonder DB-queries en zonder tenant-context. Werken op
al-opgehaalde Order-instances. Voor gebruik in
`accounts/services/account_orders_overview.py` (COMMIT_3).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import TYPE_CHECKING

from core.constants import (
    ORDER_STATUS_CANCELLED,
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_FAILED,
    ORDER_STATUS_REFUNDED,
)

if TYPE_CHECKING:
    from orders.models import Order


INACTIVE_STATUSES: frozenset[str] = frozenset(
    {
        ORDER_STATUS_COMPLETED,
        ORDER_STATUS_CANCELLED,
        ORDER_STATUS_REFUNDED,
        ORDER_STATUS_FAILED,
    }
)


def effective_fulfilment_date(order: Order) -> date | None:
    """Return de leidende fulfilment-datum voor classificatie en weergave.

    Pickup-leidend: als ``pickup_date`` is ingevuld, gebruik die. Anders
    fallback naar ``delivery_date``. Beide None geeft None terug. Een
    digital-order (recepten per mail) heeft geen van beide: de besteldag.
    """
    if order.is_digital:
        return order.fulfilment_date
    if order.pickup_date is not None:
        return order.pickup_date
    return order.delivery_date


def is_active_for_customer(order: Order, today: date) -> bool:
    """True als de order voor de klant nog 'lopend' is."""
    if order.status in INACTIVE_STATUSES:
        return False
    eff_date = effective_fulfilment_date(order)
    if eff_date is None:
        return False
    return eff_date >= today


def classify_orders(orders: Iterable[Order], today: date) -> tuple[list[Order], list[Order]]:
    """Splits orders in (active, past) en sorteer beide groepen.

    Active: oplopend op effective_date (eerstvolgende bovenaan).
    Past: aflopend op effective_date (recentste eerst). None laatst.
    """
    active: list[Order] = []
    past: list[Order] = []
    for order in orders:
        if is_active_for_customer(order, today):
            active.append(order)
        else:
            past.append(order)

    # date.min als sleutel voor None-datums; oplopend → None eerst, dus omgekeerd
    # voor sortering. Active heeft per definitie geen None (anders niet actief).
    active.sort(key=lambda o: effective_fulfilment_date(o) or date.max)
    past.sort(
        key=lambda o: effective_fulfilment_date(o) or date.min,
        reverse=True,
    )
    return active, past
