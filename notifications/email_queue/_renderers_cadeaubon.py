"""Renderer voor de bonmail (docs/features/kassa-cadeaubon.md): de code van een gekochte cadeaubon."""

from __future__ import annotations


def render_cadeaubon(tenant_id: int, context_ids: dict[str, int]) -> tuple[str, str, str, str]:
    """Mail "Je cadeaubon van <bakkerij>": per bon het bedrag, de code en tot wanneer hij geldt.

    Fail-closed: geen bestelling van deze tenant of geen uitgegeven bon = dead-letter, nooit een
    mail zonder code. De code staat alleen in deze mail aan de koper, niet in een log.
    """
    from django.template.loader import render_to_string
    from django.utils import translation
    from django.utils.translation import gettext

    from branding.models import BrandKit
    from notifications.context._brand import build_email_context
    from notifications.email_queue.render_language import huidige_presentatietaal
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order
    from vouchers.services.issuance import vouchers_for_order

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent("cadeaubon renderer needs context_ids['order_id']")
    order = (
        Order.objects.filter(pk=order_id, tenant_id=tenant_id)
        .select_related("tenant", "customer")
        .first()
    )
    if order is None:
        raise MailgunPermanent(f"cadeaubon: bestelling {order_id} niet gevonden bij deze bakkerij")
    bonnen = vouchers_for_order(order)
    if not bonnen:
        raise MailgunPermanent(f"cadeaubon: bestelling {order_id} heeft geen cadeaubon")
    context = build_email_context(order, order.tenant, BrandKit.load(order.tenant))
    with translation.override(huidige_presentatietaal()):
        onderwerp = gettext("Je cadeaubon van %(bakkerij)s") % {"bakkerij": order.tenant.name}
    context.update(
        {
            "subject": onderwerp,
            "cadeaubonnen": [
                {
                    "code": bon.code,
                    "bedrag": f"{bon.initial_amount:.2f}".replace(".", ","),
                    "geldig_tot": bon.valid_until,
                }
                for bon in bonnen
            ],
        }
    )
    html_body = render_to_string("emails/cadeaubon.html", context)
    return onderwerp, html_body, html_to_plain_text(html_body), _get_from_email(order.tenant)
