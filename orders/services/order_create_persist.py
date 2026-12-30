"""Opslagstappen die binnen create_orders bestaande atomic worden aangeroepen."""

from __future__ import annotations

from datetime import date, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from customers.models import Customer
from orders.models import Order, OrderStatusLog, PickupLocation
from orders.services.kleine_bestelling import voeg_toeslag_toe
from orders.services.order_create_prepare import PreparedOrderLines
from orders.services.order_line_writer import (
    _create_order_line,
    _create_order_lines,
    _update_order_totals,
)
from orders.services.verzendquote import post_verzendproduct
from pricing.services import get_effective_thresholds
from products.models import PriceCategory, Product

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from gifts.services.redemption import GiftRedemption
    from orders.services.order_create import OrderLineInput
    from orders.services.verzenddag import PostPlan


def _determine_production_date(
    fulfilment_type: str,
    pickup_date: date | None,
    delivery_date: date | None,
    tenant: Any,
) -> date | None:
    """Determine production_date based on fulfilment type and lead days.

    - Pickup: pickup_date - production_lead_days
    - Counter: today (always produced same day)
    - Delivery: delivery_date - production_lead_days
    """
    if fulfilment_type == "pickup" and pickup_date is not None:
        return pickup_date - timedelta(days=tenant.production_lead_days)
    elif fulfilment_type == "counter":
        return timezone.localdate()
    elif fulfilment_type == "delivery" and delivery_date is not None:
        return delivery_date - timedelta(days=tenant.production_lead_days)
    return None


def _add_shipping_line(
    order: Order,
    tenant: Tenant,
    shipping_product: Product | None,
    *,
    post: bool,
    drempel_incl: Decimal | None,
    price_category: PriceCategory,
    account: CustomerAccount | None,
) -> None:
    """Zet de verzendregel: post via de rekenregel, bezorgen met dag boven de drempel gratis.

    Post: één verzendregel met als aantal het aantal pakketten (op gewicht, anders 1).
    """
    aantal = 1
    if post:
        # Post: soort, verzendproduct en aantal pakketten uit de echte regels (verzendquote.py).
        shipping_product, aantal = post_verzendproduct(order, tenant, drempel_incl)
    elif shipping_product is not None and drempel_incl is not None:
        subtotal_incl = sum(
            (line.total_price or Decimal("0.00")) + (line.total_tax or Decimal("0.00"))
            for line in order.lines.all()
        )
        if subtotal_incl >= drempel_incl:
            shipping_product = None
    if shipping_product is not None:
        _create_order_line(order, shipping_product, aantal, price_category, account=account)


def _redeem_gift(gift: GiftRedemption | None, order: Order, price_category: PriceCategory) -> None:
    """Binnen de ordertransactie: lock, hercontrole en binding (zie gifts.services.redemption)."""
    if gift is None:
        return
    from gifts.services.redemption import redeem_gift_into_order

    redeem_gift_into_order(gift, order, price_category)


def _enforce_minimum_order_amount(order: Order, minimum: Decimal | None, gift: bool) -> None:
    """Minimumbedrag; een verzilverd cadeau (ook alleen het actiecode-cadeau) en gratis
    recepten per mail zijn vrijgesteld."""
    if gift or order.is_digital or minimum is None or minimum <= Decimal("0.00"):
        return
    if order.total < minimum:
        raise ValueError(f"Het minimale bestelbedrag is \u20ac{minimum:.2f}.")


def create_order_header(
    *,
    tenant: Tenant,
    customer: Customer,
    fulfilment_type: str,
    payment_method: str,
    pickup_date: date | None,
    delivery_date: date | None,
    pickup_location: PickupLocation | None,
    pickup_time_start: time | None,
    notes: str,
    payment_term_days: int | None,
    idempotency_key: str | None,
    wants_invoice: bool,
    created_via: str,
    plan: PostPlan | None,
) -> tuple[Order, str]:
    """Schrijf pending-basis en statuslog; caller vult adres en slaat het token op."""
    # audit: geen gebruikersactie - interne opslagstap; aanmaak staat in OrderStatusLog hieronder.
    order = Order.objects.create(
        tenant=tenant,
        customer=customer,
        fulfilment_type=fulfilment_type,
        payment_method=payment_method,
        pickup_date=pickup_date if fulfilment_type == "pickup" else None,
        delivery_date=delivery_date if fulfilment_type == "delivery" else None,
        pickup_location=pickup_location if fulfilment_type == "pickup" else None,
        pickup_time_start=pickup_time_start if fulfilment_type == "pickup" else None,
        status="pending",
        order_date=timezone.now(),
        production_date=_determine_production_date(
            fulfilment_type, pickup_date, delivery_date, tenant
        ),
        # Counter = direct sale; digital = recept per mail: geen inbox-melding nodig.
        is_seen=fulfilment_type in ("counter", "digital"),
        total=Decimal("0.00"),
        total_tax=Decimal("0.00"),
        notes=notes,
        payment_term_days=payment_term_days,
        idempotency_key=idempotency_key,
        wants_invoice=wants_invoice,
        created_via=created_via,
        shipping_method=plan.shipping_method if plan else "",
    )

    # Set tracking token
    plain_token = order.set_tracking_token()

    # Log the initial status
    OrderStatusLog.objects.create(
        order=order,
        old_status="",
        new_status="pending",
        via="system",
        reason="Order aangemaakt",
    )

    return order, plain_token


def populate_order_lines(
    order: Order,
    lines: list[OrderLineInput],
    prepared: PreparedOrderLines,
    *,
    tenant: Tenant,
    account: CustomerAccount | None,
    actor: AbstractBaseUser | AnonymousUser | None,
    gift: GiftRedemption | None,
    shipping_product: Product | None,
    plan: PostPlan | None,
    fulfilment_type: str,
) -> None:
    """Regels, verzilvering, toeslagen en totalen; minimumcontrole vóór finalisatie."""
    if order.tenant_id != tenant.pk:
        raise ValueError("Order hoort niet bij deze tenant.")
    products, price_category, promo = prepared.products, prepared.price_category, prepared.promo
    # Create order lines (vrije regel -> gedeelde fail-closed service)
    _create_order_lines(order, lines, products, price_category, account, actor)
    _redeem_gift(gift, order, price_category)
    if promo is not None and not promo.is_discount:  # vóór de verzendregel: zak telt mee
        from promotions.services.redemption import redeem_promo_into_order

        redeem_promo_into_order(promo, order, price_category)

    # Resolve effective thresholds via cascade
    thresholds = get_effective_thresholds(
        tenant=tenant,
        price_category=price_category,
        account=account,
    )

    _add_shipping_line(
        order,
        tenant,
        shipping_product if plan is None else None,
        post=plan is not None,
        drempel_incl=thresholds.free_shipping_threshold,
        price_category=price_category,
        account=account,
    )
    bezorgen = fulfilment_type == "delivery" and plan is None
    voeg_toeslag_toe(order, account, price_category, bezorgen=bezorgen)

    # Update totals
    _update_order_totals(order)

    # Minimum order amount check; een verzilverd afhaalcadeau is vrijgesteld.
    _enforce_minimum_order_amount(
        order,
        thresholds.minimum_order_amount,
        gift is not None or (promo is not None and not lines),
    )
    if promo is not None and promo.is_discount:
        # Na drempels en minimum: die rekenen op het mandbedrag vóór korting (feature-doc).
        from promotions.services.redemption_discount import redeem_discount_into_order

        if redeem_discount_into_order(promo, order) > 0:
            _update_order_totals(order)
