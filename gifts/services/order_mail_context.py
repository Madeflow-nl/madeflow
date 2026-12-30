"""Readonly cadeaucontext voor de gewone ordermails (spec 31).

Leest de opgeslagen binding (``GiftGrant.order``) in één query. Maakt niets aan:
geen recht, geen order, geen mail-event.

Het doorgeefblok staat niet meer in de bestelbevestiging (besluit sep
2026): doorgeven krijgt een eigen mail twee dagen na het ophalen
(``gifts/services/forward_mail.py``). De bevestiging draagt alleen de
orderinformatie; de mail bevat nooit de cadeaucode.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from gifts.models import GiftGrant

if TYPE_CHECKING:
    from orders.models import Order


def build_gift_order_mail_context(order: Order) -> dict[str, Any]:
    """Cadeaukeys voor de ordermailcontext; leeg dict bij een gewone bestelling.

    Keys bij een cadeauorder: ``gift_order`` (True), ``gift_line_id`` en
    ``gift_product_name``. Eén query, geen schrijfacties.
    """
    if order.pk is None:
        return {}
    grant = (
        GiftGrant.objects.filter(tenant_id=order.tenant_id, order_id=order.pk)
        .select_related("product")
        .first()
    )
    if grant is None:
        return {}
    return {
        "gift_order": True,
        "gift_line_id": grant.order_line_id,
        "gift_product_name": grant.product.name,
    }
