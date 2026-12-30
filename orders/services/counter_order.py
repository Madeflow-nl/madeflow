"""Methode-onafhankelijke kern van een toonbankbetaling (kassa-counter).

Hier leeft alles wat niet afhangt van HOE de klant betaalt: de idempotentie-check,
het aanmaken van de onbetaalde counter-Order, en de afronding van een EUR 0-order.
De betaalspecifieke helft zit in de starters die hierop bouwen:
:pyfunc:`orders.services.counter_qr_payment.start_counter_qr_payment` (Mollie, de
QR aan de balie) en de bitcoin-variant. Zo is er één pad voor de ordervorming en
verschilt alleen de betaaldienst, geen duplicatie.

Waarheids-contract:

- ``create_counter_order`` maakt een **onbetaalde** counter-Order
  (``fulfilment_type="counter"``, ``created_via=KASSA``). Nooit op betaald of
  afgerond zetten; dat doet uitsluitend de webhook van de gekozen betaaldienst.
- **Fail-closed** via de hergebruikte bouwstenen: ``create_order`` weigert lege
  regels en een onbekende prijs-categorie, en ``line_input_from_payload`` weigert
  een vrij bedrag boven het meegegeven plafond. Het plafond komt van de caller,
  want dat is kanaal-kennis: de kassa geeft het per-tenant maximum mee, het
  self-service-ophaalpunt kent geen vrije regels. Geen betaalmethode mag een
  achterdeur om dat plafond zijn.
- ``finalize_zero_amount_counter_order`` rondt een EUR 0-order direct af, omdat
  er dan geen betaaldienst en dus geen webhook aan te pas komt. Hoort altijd
  vóór de betaal-tak aangeroepen te worden: elke betaaldienst weigert een bedrag
  van nul.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.db import transaction

from customers.services import get_or_create_counter_customer
from orders.models import Order, OrderCreatedVia
from orders.services.line_input import line_input_from_payload
from orders.services.order_create import create_order

if TYPE_CHECKING:
    from collections.abc import Callable
    from decimal import Decimal

    from core.models import Tenant
    from orders.services.losse_bon import LosseBon
    from promotions.services.redemption import PromoRedemptionInput


def find_existing_counter_order(*, tenant: Tenant, idempotency_key: UUID) -> Order | None:
    """Geef de eerder gestarte counter-order met deze sleutel, of None.

    De idempotentie-poort: een dubbelklik aan de kassa mag nooit een tweede
    order of een tweede betaling opleveren.
    """
    existing: Order | None = (
        Order.objects.for_tenant(tenant).filter(idempotency_key=idempotency_key).first()
    )
    return existing


def create_counter_order(
    *,
    tenant: Tenant,
    lines: list[dict[str, Any]],
    idempotency_key: UUID,
    payment_method: str,
    receipt_email: str = "",
    price_category_slug: str = "retail",
    free_amount_cap: Decimal | None = None,
    losse_bon: LosseBon | None = None,
    promo: PromoRedemptionInput | None = None,
    na_aanmaken: Callable[[Order], object] | None = None,
) -> Order:
    """Maak de onbetaalde counter-order. Zie de module-docstring voor het contract.

    ``promo`` (actiecode) en ``na_aanmaken`` (bv. de handmatige kassakorting) lopen in
    dezelfde transactie als de order, zodat een weigering alles terugrolt.

    Met ``losse_bon`` (extra's bij een afhaalorder) komt de order op naam van die
    klant, tegen diens prijs; zonder op de toonbankklant.
    """
    # audit: geen gebruikersactie - hier ontstaat alleen de order; de afgeronde
    # verkoop wordt gelogd in finalize_counter_order_after_payment (webhook).
    line_inputs = [line_input_from_payload(line, amount_cap=free_amount_cap) for line in lines]

    with transaction.atomic():
        order, _token = create_order(
            customer=losse_bon.customer if losse_bon else get_or_create_counter_customer(tenant),
            account=losse_bon.account if losse_bon else None,
            lines=line_inputs,
            fulfilment_type="counter",
            payment_method=payment_method,
            tenant=tenant,
            price_category_slug=losse_bon.price_category_slug if losse_bon else price_category_slug,
            notes=losse_bon.notes if losse_bon else "",
            created_via=OrderCreatedVia.KASSA,
            idempotency_key=str(idempotency_key),
            promo=promo,
        )
        if na_aanmaken is not None:
            na_aanmaken(order)
        if receipt_email:
            order.receipt_email = receipt_email
            order.save(update_fields=["receipt_email", "updated_at"])
    return order


def finalize_zero_amount_counter_order(order: Order) -> None:
    """Rond een EUR 0-order direct af (settle + completed + bon).

    Bijvoorbeeld een 100 procent-kortingsklant: er komt geen betaaldienst aan te
    pas, dus er vuurt ook geen webhook die de verkoop zou afronden. Doet hier wat
    de webhook anders na een betaling doet.
    """
    from orders.services.order_creation_flow import (
        finalize_counter_order_after_payment,
        settle_zero_amount_order,
    )

    with transaction.atomic():
        settle_zero_amount_order(order)
        finalize_counter_order_after_payment(order)
