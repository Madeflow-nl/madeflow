"""Een post-bestelling als ingepakt melden (docs/features/verzendkoppeling.md, "Ingepakt").

Waarheids-contract: ``Order.ingepakt_op`` wordt precies één keer gezet, met een
conditionele update. Alleen de aanroep die die ene rij raakt logt (en later: mailt), dus
een dubbele klik of twee apparaten tegelijk geven nooit een tweede melding. De orderstatus
verandert niet: een post-bestelling blijft ``processing`` tot de eerste scan.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone
from django.utils.translation import gettext

from core.services.activity_log import log_activity
from orders.services._order_ingepakt_email import enqueue_order_ingepakt


class IngepaktGeweigerd(ValueError):
    """Deze bestelling kan niet als ingepakt gemeld worden; de reden is voor de bakker."""


def ingepakt_weigerreden(tenant: Any, order: Any) -> str | None:
    """Waarom deze bestelling niet als ingepakt kan, of ``None``. Fail-closed."""
    nummer = order.order_number or order.pk
    if order.tenant_id != tenant.pk:
        return gettext("Deze bestelling hoort niet bij jouw bakkerij.")
    if not order.shipping_method:
        return gettext("Bestelling %(nummer)s gaat niet per post.") % {"nummer": nummer}
    if order.status != "processing":
        return gettext("Bestelling %(nummer)s kan nu niet als ingepakt gemeld worden.") % {
            "nummer": nummer
        }
    from orders.services.herroeping import herroeping_weigerreden

    return herroeping_weigerreden(order)


def markeer_ingepakt(*, tenant: Any, order: Any, actor: Any, request: Any = None) -> bool:
    """Meld de bestelling als ingepakt. ``True`` als dit de eerste melding was.

    Raises:
        IngepaktGeweigerd: niet van deze bakkerij, geen post of niet betaald/open.
    """
    from django.db import transaction

    from orders.models import Order

    with transaction.atomic():
        # Lock zoals het vastleggen van een herroeping: die twee mogen elkaar niet kruisen.
        Order.objects.for_tenant(tenant).select_for_update().filter(pk=order.pk).first()
        reden = ingepakt_weigerreden(tenant, order)
        if reden:
            raise IngepaktGeweigerd(reden)
        moment = timezone.now()
        geraakt = (
            Order.objects.for_tenant(tenant)
            .filter(pk=order.pk, ingepakt_op__isnull=True, status="processing")
            .exclude(shipping_method="")
            .update(ingepakt_op=moment)
        )
    if geraakt != 1:
        return False
    order.ingepakt_op = moment
    log_activity(
        tenant=tenant,
        actor=actor,
        action="order_ingepakt",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or str(order.pk),
        request=request,
    )
    enqueue_order_ingepakt(order)
    return True


def markeer_ingepakt_reeks(
    *, tenant: Any, orders: Any, actor: Any, request: Any = None
) -> tuple[list[Any], list[str]]:
    """Meld een reeks bestellingen als ingepakt: (nieuw gemeld, redenen van weigering).

    Een bestelling die al ingepakt was telt niet als nieuw en is geen fout.
    """
    gelukt: list[Any] = []
    redenen: list[str] = []
    for order in orders:
        try:
            if markeer_ingepakt(tenant=tenant, order=order, actor=actor, request=request):
                gelukt.append(order)
        except IngepaktGeweigerd as exc:
            redenen.append(str(exc))
    return gelukt, redenen
