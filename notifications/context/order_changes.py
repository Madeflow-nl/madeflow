"""Email-context bouwers voor wijzigings-meldingen aan de klant.

Bevat: order-cancelled, order-modified, pickup-date-changed,
pickup-location-changed.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext

from branding.models import BrandKit
from core.constants import GIFT_VOUCHER_METHOD

from ._brand import _get_base_context, build_email_context
from ._helpers import (
    _build_order_lines,
    _build_product_lines,
    _format_dutch_date,
    _format_price,
    _get_delivery_context,
    _get_payment_display,
    _get_pickup_context,
    _get_vat_rate_display,
    _in_mailtaal,
    _verschil_terug,
)

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from orders.models import Order
    from payments.models import Refund


@_in_mailtaal
def build_order_cancelled_context(order: Order) -> dict[str, Any]:
    """Build context for order cancellation email.

    Onderwerp en bedragen in de presentatietaal van de mail (77T007), daarbuiten NL.
    """
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit)
    else:
        context = _get_base_context()

    bakkerij = tenant.name if tenant else "de bakkerij"

    context.update(
        {
            "subject": gettext("Je bestelling is geannuleerd"),
            "preheader": f"Je bestelling bij {bakkerij} is helaas geannuleerd",
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "order_lines": _build_order_lines(order, tenant.get_shop_domain() if tenant else ""),
            "total_incl_vat": _format_price(order.total_incl_vat),
            "subtotal": _format_price(order.total_excl_vat),
            "vat": _format_price(order.vat_amount) if order.vat_amount else "",
            "vat_rate_display": _get_vat_rate_display(order),
            "total": _format_price(order.total_incl_vat),
            "cancellation_reason": order.cancellation_reason or "",
            # refund_info: True zodra er een actieve refund-poging bestaat
            # (Refund.status in queued/pending/processing/refunded). `failed`
            # en `canceled` tellen niet — daar krijgt de klant geen geld
            # terug en moet hij geen verkeerde verwachting krijgen. Fallback
            # op `order.refunded_at` voor pre-COMMIT_3 historische data.
            "refund_info": _has_active_refund(order),
            "refund_amount": _refund_amount(order),
            "voucher_restored_amount": _voucher_restored_amount(order),
        }
    )

    return context


def _money_refunds(order: Order) -> QuerySet[Refund]:
    """Refunds van deze bestelling die als geld teruggaan: zonder creditfactuur en zonder bondeel."""
    from django.db.models import Q

    from payments.models import Refund

    # Een sleutel die ontbreekt geeft in SQL NULL; een kale exclude zou die refunds ook wegfilteren.
    return Refund.objects.filter(payment__order=order, credit_note__isnull=True).filter(
        Q(metadata__method__isnull=True) | ~Q(metadata__method=GIFT_VOUCHER_METHOD)
    )


def _voucher_restored_amount(order: Order) -> str:
    """Bedrag dat bij het annuleren terug op de cadeaubon is gezet, geformatteerd."""
    from django.db.models import Sum

    from payments.models import Refund

    amount = Refund.objects.filter(
        payment__order=order,
        credit_note__isnull=True,
        metadata__method=GIFT_VOUCHER_METHOD,
        status=Refund.STATUS_REFUNDED,
    ).aggregate(total=Sum("amount"))["total"]
    return _format_price(amount) if amount else ""


def _has_active_refund(order: Order) -> bool:
    """True bij een Refund-record met non-terminal-failed/canceled status, of als order.refunded_at gezet is."""
    from payments.models import Refund

    if order.refunded_at is not None:
        return True
    # Een refund van een creditfactuur is geen terugbetaling van deze bestelling,
    # en een bondeel dat terug op de cadeaubon staat gaat niet via Mollie.
    return (
        _money_refunds(order)
        .filter(
            status__in=[
                Refund.STATUS_QUEUED,
                Refund.STATUS_PENDING,
                Refund.STATUS_PROCESSING,
                Refund.STATUS_REFUNDED,
            ],
        )
        .exists()
    )


def _refund_amount(order: Order) -> str:
    """Bedrag van de meest recente paid Mollie-payment, geformatteerd zoals andere prijzen."""
    from django.db.models import Sum

    from payments.models import Refund

    # Alleen de terugbetaling van de bestelling, niet die van een creditfactuur
    # en niet het bondeel dat terug op de cadeaubon staat.
    amount = (
        _money_refunds(order)
        .exclude(status__in=[Refund.STATUS_FAILED, Refund.STATUS_CANCELED])
        .aggregate(total=Sum("amount"))["total"]
    )
    return _format_price(amount) if amount else ""


@_in_mailtaal
def build_pickup_date_changed_context(order: Order, old_date: date | None = None) -> dict[str, Any]:
    """Context voor een gewijzigde afhaal- of bezorgdatum; onderwerp in de mailtaal (77T011).

    Bezorg-orders krijgen dezelfde mail met "bezorgdatum"-bewoording en het
    bezorg-blok (adres) i.p.v. het afhaal-blok (locatie/tijdsblok).
    """
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit)
    else:
        context = _get_base_context()

    is_delivery = order.fulfilment_type == "delivery"
    fulfilment = _get_delivery_context(order) if is_delivery else _get_pickup_context(order)
    datum_label = "bezorgdatum" if is_delivery else "afhaaldatum"

    context.update(
        {
            "subject": (
                gettext("Je bezorgdatum is gewijzigd")
                if is_delivery
                else gettext("Je afhaaldatum is gewijzigd")
            ),
            "preheader": f"De {datum_label} van je bestelling is gewijzigd",
            "is_delivery": is_delivery,
            "datum_label": datum_label,
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "oude_datum": _format_dutch_date(old_date),
            "nieuwe_datum": _format_dutch_date(order.fulfilment_date),
            "product_lines": _build_product_lines(
                order, tenant.get_shop_domain() if tenant else ""
            ),
            **fulfilment,
        }
    )

    return context


@_in_mailtaal
def build_pickup_location_changed_context(
    order: Order,
    old_location_name: str = "",
) -> dict[str, Any]:
    """Build context for pickup location changed notification."""
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit)
    else:
        context = _get_base_context()

    pickup = _get_pickup_context(order)

    context.update(
        {
            "subject": gettext("Je afhaallocatie is gewijzigd"),
            "preheader": "De afhaallocatie van je bestelling is gewijzigd",
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "oude_locatie": old_location_name,
            "nieuwe_locatie": order.pickup_location.name if order.pickup_location else "",
            "product_lines": _build_product_lines(
                order, tenant.get_shop_domain() if tenant else ""
            ),
            **pickup,
        }
    )

    return context


@_in_mailtaal
def build_order_modified_context(order: Order) -> dict[str, Any]:
    """Context voor "bestelling aangepast" via de directe route (producten of datum).

    Volledig orderoverzicht: regels, prijzen, afhaalinfo. Onderwerp in de mailtaal (77T010).
    """
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit)
    else:
        context = _get_base_context()

    shop_domain = tenant.get_shop_domain() if tenant else ""
    order_lines = _build_order_lines(order, shop_domain)
    pickup = _get_pickup_context(order)
    total = _format_price(order.total_incl_vat)

    context.update(
        {
            "subject": gettext("Je bestelling is aangepast"),
            "preheader": gettext("Je bestelling is aangepast"),
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "order_lines": order_lines,
            "total_incl_vat": total,
            "subtotal": _format_price(order.total_excl_vat),
            "vat": _format_price(order.vat_amount) if order.vat_amount else "",
            "vat_rate_display": _get_vat_rate_display(order),
            "total": total,
            "fulfilment_type": order.fulfilment_type,
            **pickup,
            "payment_method": order.payment_method or "",
            "payment_display": _get_payment_display(order),
            "verschil_terug": _verschil_terug(order),
        }
    )

    return context
