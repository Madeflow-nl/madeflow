"""Renderers voor de mails bij verzenden per post (docs/features/verzendkoppeling.md).

Eigen module: ``_renderers.py`` zit dicht bij de 1000-regelgrens.
"""

from __future__ import annotations


def render_order_ingepakt(tenant_id: int, context_ids: dict[str, int]) -> tuple[str, str, str, str]:
    """Render de ingepakt-mail (klant) voor één order."""
    from django.template.loader import render_to_string

    from notifications.context.verzendmails import build_order_ingepakt_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text
    from orders.models import Order

    order_id = context_ids.get("order_id")
    if order_id is None:
        raise MailgunPermanent("order_ingepakt renderer needs context_ids['order_id']")
    try:
        order = (
            # tenant-unscoped: tenant_id wordt direct na ophalen gecontroleerd, vóór context en rendering; regressie in tests_renderer_tenant_guards.
            Order.objects.select_related("tenant", "customer")
            .prefetch_related("lines__product")
            .get(pk=order_id)
        )
    except Order.DoesNotExist as exc:
        raise MailgunPermanent(f"order_ingepakt: order {order_id} not found") from exc
    if order.tenant_id != tenant_id:
        raise MailgunPermanent(
            f"order_ingepakt: tenant mismatch (expected {tenant_id}, got {order.tenant_id})"
        )
    context = build_order_ingepakt_context(order)
    html_body = render_to_string("emails/order_ingepakt.html", context)
    return (
        str(context["subject"]),
        html_body,
        html_to_plain_text(html_body),
        _get_from_email(order.tenant),
    )
