"""Mollie-QR-betaling aan de toonbank (kassa-counter).

Dunne betaal-helft bovenop de methode-onafhankelijke kern in
:pymod:`orders.services.counter_order`: die maakt de onbetaalde counter-Order,
hier komt de Mollie-payment erbij en de checkout-URL eruit. Zowel de kassa
(``kassa.services.checkout.start_qr_sale``, die er alleen een QR-data-URI omheen
legt) als de publieke self-service-ophaalpunt-view roepen deze primitive aan,
zodat er één pad is - geen duplicatie.

Waarheids-contract:

- Maakt een **counter-Order** (``fulfilment_type="counter"``,
  ``payment_method="mollie"``) die NIET betaald is, plus een Mollie-payment, en
  geeft de Mollie-``checkout_url`` terug. De order wordt pas op ``paid`` +
  ``completed`` gezet door de Mollie-webhook (zie ``finalize_counter_order_after_payment``)
  - hier NOOIT op betaald zetten.
- **Idempotent** op ``idempotency_key``: een tweede aanroep met dezelfde key
  hergebruikt de bestaande order + de eerder verkregen checkout-URL (geen tweede
  order, geen tweede Mollie-call).
- **Fail-closed** via de hergebruikte bouwstenen: ``create_counter_order`` weigert
  lege regels / onbekende prijs-categorie / een te hoog vrij bedrag, en
  ``create_payment`` faalt op een ontbrekende/ongeldige Mollie-config - dan
  ontstaat er geen order met een half-afgemaakte betaling.
- De assortiment-/zichtbaarheidsrestrictie hoort NIET hier (de kassa verkoopt
  via dezelfde primitive bewust kassa-only producten); die is een kanaal-regel
  aan de buitendeur (de self-service-serializer).
- Een regel is OF een productregel OF een **vrije regel** (los bedrag); de
  omzetting en het plafond zitten in ``counter_order``, gedeeld met het
  contant-, pin- en bitcoin-pad.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from orders.services.counter_order import (
    create_counter_order,
    finalize_zero_amount_counter_order,
    find_existing_counter_order,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from decimal import Decimal

    from core.models import Tenant
    from orders.models import Order
    from orders.services.losse_bon import LosseBon
    from promotions.services.redemption import PromoRedemptionInput


@dataclass
class CounterQrPayment:
    order: Order
    checkout_url: str
    created: bool


def start_counter_qr_payment(
    *,
    tenant: Tenant,
    lines: list[dict[str, Any]],
    idempotency_key: UUID,
    redirect_url: str,
    webhook_url: str,
    receipt_email: str = "",
    price_category_slug: str = "retail",
    free_amount_cap: Decimal | None = None,
    losse_bon: LosseBon | None = None,
    promo: PromoRedemptionInput | None = None,
    na_aanmaken: Callable[[Order], object] | None = None,
) -> CounterQrPayment:
    """Start een QR-counter-betaling. Zie de module-docstring voor het contract."""
    from payments.services import PaymentService

    existing = find_existing_counter_order(tenant=tenant, idempotency_key=idempotency_key)
    if existing is not None:
        pay = existing.payments.order_by("-created_at").first()
        url = str((pay.metadata or {}).get("checkout_url", "")) if pay else ""
        return CounterQrPayment(order=existing, checkout_url=url, created=False)

    order = create_counter_order(
        tenant=tenant,
        lines=lines,
        idempotency_key=idempotency_key,
        payment_method="mollie",
        receipt_email=receipt_email,
        price_category_slug=price_category_slug,
        free_amount_cap=free_amount_cap,
        losse_bon=losse_bon,
        promo=promo,
        na_aanmaken=na_aanmaken,
    )

    # Token in de redirect: de bedankpagina resolvet hiermee de order. De
    # idempotente tak hierboven hergebruikt de payment waarvan de redirect-URL
    # dit token al bevat. Mollie-call buiten de transactie (geen DB-lock tijdens HTTP).
    redirect_url = f"{redirect_url.rstrip('/')}/{order.tracking_token}/"

    if order.total is not None and order.total <= 0:
        # EUR 0-order: geen Mollie, direct afronden. checkout_url wijst naar de
        # bedankpagina zodat de kassa daar meteen heen navigeert.
        finalize_zero_amount_counter_order(order)
        return CounterQrPayment(order=order, checkout_url=redirect_url, created=True)

    payment, checkout_url = PaymentService(tenant=tenant).create_payment(
        order=order, redirect_url=redirect_url, webhook_url=webhook_url
    )
    payment.metadata = {**(payment.metadata or {}), "checkout_url": checkout_url}
    payment.save(update_fields=["metadata", "updated_at"])

    return CounterQrPayment(order=order, checkout_url=checkout_url, created=True)
