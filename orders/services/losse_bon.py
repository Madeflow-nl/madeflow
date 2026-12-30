"""Losse bon: extra's bij een afhaalorder als toonbankverkoop op naam van de klant.

Een afhaalorder met een factuur mag aan de kassa niet meer veranderen. De extra's
worden daarom een eigen counter-order, op naam van de klant van die afhaalorder,
met diens prijscategorie en persoonlijke korting. Zie
``docs/features/kassa-upsell-gefactureerd.md``.

Waarheids-contract:

- De klant, het account, de prijscategorie en de notitie komen altijd van hier,
  nooit uit de payload van de kassa.
- **Fail-closed** (ADR-0002 regel 2): onbekend, andere tenant, geen afhaalorder,
  geannuleerd of een systeemklant -> ``ValueError``. De serializer doet dezelfde
  selectie aan de buitendeur via :func:`losse_bon_orders`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.utils.translation import gettext

from accounts.utils import account_for_customer
from orders.models import Order

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from accounts.models import CustomerAccount
    from core.models import Tenant
    from customers.models import Customer


@dataclass(frozen=True)
class LosseBon:
    """Wie de losse bon krijgt en tegen welke prijs."""

    customer: Customer
    account: CustomerAccount | None
    price_category_slug: str
    notes: str
    extra_bij: str


def losse_bon_orders(tenant: Tenant) -> QuerySet[Order]:
    """Afhaalorders waar een losse bon bij mag: tenant, niet geannuleerd, echte klant."""
    orders: QuerySet[Order] = (
        Order.objects.for_tenant(tenant)
        .filter(fulfilment_type="pickup", customer__is_system=False)
        .exclude(status="cancelled")
    )
    return orders


def losse_bon_voor(tenant: Tenant, order_id: int) -> LosseBon:
    """Bepaal klant, account, prijs en notitie voor een losse bon bij ``order_id``.

    Raises:
        ValueError: de order hoort niet bij deze tenant, is geen afhaalorder, is
            geannuleerd of staat op de toonbankklant.
    """
    # audit: geen gebruikersactie - alleen lezen; de verkoop zelf wordt gelogd.
    order = losse_bon_orders(tenant).select_related("customer").filter(pk=order_id).first()
    if order is None or order.customer is None:
        raise ValueError(gettext("Onbekende afhaal-order."))
    customer = order.customer
    nummer = order.order_number or str(order.pk)
    return LosseBon(
        customer=customer,
        account=account_for_customer(customer),
        price_category_slug=customer.effective_price_category_slug,
        notes=f"Extra bij {nummer}",
        extra_bij=nummer,
    )


def losse_bon_of_none(tenant: Tenant, order_id: int | None) -> LosseBon | None:
    """``losse_bon_voor`` als er een afhaalorder is meegegeven, anders None (toonbankklant)."""
    return losse_bon_voor(tenant, order_id) if order_id is not None else None
