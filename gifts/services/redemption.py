"""Verzilveren: cadeaurecht, gratis orderregel en order in één databasetransactie.

``prepare_gift_redemption`` controleert vooraf (zonder lock) en levert een kleine
servercontext; ``redeem_gift_into_order`` draait binnen de ordertransactie van
``create_order``, lockt het recht, controleert opnieuw en bindt recht, regel en
order vóór finalisatie en bevestigingsmail. Een rollback verbruikt niets.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction

from core.models import Tenant
from core.services.activity_log import log_activity
from gifts.services.quote import (
    GIFT_INVALID,
    GIFT_NO_EXTRA,
    GiftCredential,
    GiftQuoteError,
    require_gift_order_context,
    resolve_gift_grant,
)
from orders.models import Order, OrderLine
from orders.services.order_line_writer import create_gift_order_line
from products.models import PriceCategory

if TYPE_CHECKING:
    from orders.services.order_create import OrderLineInput


@dataclass(frozen=True)
class GiftRedemption:
    """Servercontext voor ``create_order``; geen clientvlag die iets vrijstelt.

    Alleen de credential telt: verzilveren lost het recht onder lock opnieuw op en
    weigert als het niet exact dit recht bij deze tenant is.
    """

    tenant_id: int
    grant_id: int
    product_id: int
    credential: GiftCredential


def prepare_gift_redemption(tenant: Tenant, credential: GiftCredential) -> GiftRedemption:
    """Vooraf controleren zonder te reserveren; verzilveren toetst later opnieuw."""
    # audit: geen gebruikersactie - readonly voorcontrole, verzilveren logt zelf
    grant = resolve_gift_grant(tenant, credential)
    return GiftRedemption(tenant.pk, grant.pk, grant.product_id, credential)


def gift_capacity_line(redemption: GiftRedemption) -> OrderLineInput:
    """De cadeau-eenheid telt mee voor beschikbaarheid, cutoff en capaciteit."""
    from orders.services.order_create import OrderLineInput

    return OrderLineInput(product_id=redemption.product_id, quantity=1)


def redeem_gift_into_order(
    redemption: GiftRedemption, order: Order, price_category: PriceCategory
) -> OrderLine:
    """Lock, hercontrole, gratis regel en binding; alleen binnen een transactie.

    Twee gelijktijdige orders met hetzelfde recht: de tweede wacht op de rijlock,
    ziet daarna de binding en faalt, waardoor zijn hele order terugrolt.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Verzilveren kan alleen binnen de ordertransactie.")
    if order.tenant_id != redemption.tenant_id:
        raise GiftQuoteError(GIFT_INVALID)
    grant = resolve_gift_grant(order.tenant, redemption.credential, lock=True)
    if grant.pk != redemption.grant_id or grant.product_id != redemption.product_id:
        raise GiftQuoteError(GIFT_INVALID)
    require_gift_order_context(
        grant, [], fulfilment_type=order.fulfilment_type, price_category=price_category
    )
    gift_ids = {grant.product_id, grant.product.parent_id} - {None}
    if order.lines.filter(product_id__in=gift_ids).exists():
        raise GiftQuoteError(GIFT_NO_EXTRA, "extra")
    line = create_gift_order_line(order, grant.product, price_category)
    grant.order = order
    grant.order_line = line
    grant.save(update_fields=["order", "order_line"])
    log_activity(
        tenant=order.tenant,
        actor=None,
        action="gift_redeemed",
        target_type="gift_grant",
        target_id=grant.pk,
        target_label=f"cadeau {grant.pk}",
        changes={"order_id": order.pk, "order_line_id": line.pk},
    )
    return line
