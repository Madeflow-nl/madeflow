"""Email-context bouwers voor on-account / factuur-flow.

Bevat: order-on-account, payment-received, order-reminder.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils import timezone
from django.utils.translation import gettext

from branding.models import BrandKit
from core.services.host_urls import host_url

from ._brand import _build_brand_context, _get_base_context, build_email_context
from ._helpers import (
    _build_order_lines,
    _format_date,
    _format_price,
    _get_customer_details,
    _get_cutoff_parts,
    _get_delivery_context,
    _get_payment_display,
    _get_pickup_context,
    _get_vat_rate_display,
    _get_voornaam,
    _in_mailtaal,
)
from .order_lifecycle import _apply_gift_context

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from orders.models import Order


@_in_mailtaal
def build_order_on_account_context(order: Order) -> dict[str, Any]:
    """Build context for order confirmation on-account email.

    Een cadeauorder krijgt dezelfde readonly cadeaukeys als de gewone
    bevestiging; het betaalde deel blijft "Op rekening". Onderwerp en preheader in de
    presentatietaal van de mail (77T004), daarbuiten NL.
    """
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit)
    else:
        context = _get_base_context()

    shop_domain = tenant.get_shop_domain() if tenant else ""
    order_lines = _build_order_lines(order, shop_domain)
    if order.fulfilment_type == "delivery":
        fulfilment_context = _get_delivery_context(order)
    else:
        fulfilment_context = _get_pickup_context(order)
    total = _format_price(order.total_incl_vat)

    payment_due_date = ""
    if order.payment_due_date:
        payment_due_date = _format_date(order.payment_due_date)

    context.update(
        {
            "subject": gettext("Je bestelling is gelukt, %(naam)s!")
            % {"naam": _get_voornaam(order)},
            "preheader": gettext("Bestelling %(nummer)s - betaling op rekening")
            % {"nummer": order.order_number},
            "order_number": order.order_number or "",
            "order_date": _format_date(order.order_date),
            "customer_name": order.customer.name if order.customer else "",
            "order_lines": order_lines,
            "total_incl_vat": total,
            "subtotal": _format_price(order.total_excl_vat),
            "vat": _format_price(order.vat_amount) if order.vat_amount else "",
            "vat_rate_display": _get_vat_rate_display(order),
            "total": total,
            "fulfilment_type": order.fulfilment_type,
            **fulfilment_context,
            "payment_display": _get_payment_display(order),
            "customer_details": _get_customer_details(order),
            "cutoff": _get_cutoff_parts(order, tenant),
            "payment_term_days": order.payment_term_days or 0,
            "payment_due_date": payment_due_date,
        }
    )
    # Cadeauorder op rekening (spec 33): cadeauregel gratis, rest op rekening.
    _apply_gift_context(context, order)

    return context


@_in_mailtaal
def build_payment_received_context(order: Order) -> dict[str, Any]:
    """Context voor "betaling ontvangen" op rekening; onderwerp in de mailtaal (77T009)."""
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit)
    else:
        context = _get_base_context()

    context.update(
        {
            "subject": gettext("Betaling ontvangen voor bestelling %(nummer)s")
            % {"nummer": order.order_number},
            "preheader": "Je betaling is in goede orde ontvangen",
            "customer_name": order.customer.name if order.customer else "",
            "order_number": order.order_number or "",
            "amount": _format_price(order.total_incl_vat),
            "payment_date": _format_date(timezone.now()),
        }
    )

    return context


@_in_mailtaal
def build_order_reminder_context(
    account: CustomerAccount,
    featured_products: list[dict[str, str]] | None = None,
    next_date: str = "",
    shop_url: str = "",
) -> dict[str, Any]:
    """Context voor de bestelherinnering; onderwerp en preheader in de mailtaal (77T017)."""
    tenant = account.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = _build_brand_context(tenant, brandkit)
    else:
        context = _get_base_context()

    shop_domain = tenant.get_shop_domain() if tenant else ""
    if not shop_url:
        shop_url = host_url(shop_domain) if shop_domain else ""

    full_name = account.customer.name or ""
    voornaam = full_name.split()[0] if full_name else ""

    context.update(
        {
            "subject": gettext("Tijd om te bestellen bij %(bakkerij)s!")
            % {"bakkerij": tenant.name if tenant else gettext("de bakkerij")},
            "preheader": gettext("Hé %(naam)s, vergeet je niet te bestellen?") % {"naam": voornaam},
            "voornaam": voornaam,
            "bakkerij_naam": tenant.name if tenant else gettext("de bakkerij"),
            "shop_url": shop_url,
            "featured_products": featured_products or [],
            "next_date": next_date,
        }
    )

    # Afmeld-/voorkeuren-knoppen via het nieuwe Customer-token (footer-partial).
    if tenant:
        from notifications.context._footer import build_footer_context

        context.update(
            build_footer_context(account.customer, tenant, afmeld_soort="bestelherinnering")
        )

    return context
