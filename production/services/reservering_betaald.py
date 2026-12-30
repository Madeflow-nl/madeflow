"""Reserveer direct: betaald, maar ligt het brood er nog? Vóór de order actief wordt.

De Mollie-webhook roept dit aan vóór ``_activate_paid_order``. Onder hetzelfde
winkelslot als het vastleggen kijkt de server of er (zonder deze reservering) nog
genoeg ligt. Zo ja: de order wordt gewoon actief (bevestigingsmail gaat mee) en
de kassa krijgt een melding. Zo nee (aan de toonbank verkocht, of na de
vastlegtijd betaald terwijl het weg is): annuleren met terugbetaling via Mollie,
de bestaande annuleringsmail met de reden, en een melding op de kassa. Nooit een
bevestiging én een terugbetaling. Zie ``docs/features/reserveer-direct.md``.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from django.db.models import Sum
from django.utils import timezone

from core.logging import get_logger
from orders.models import Order, PickupLocation
from orders.services.order_cancel import OrderCancelService
from production.models import OnlineReservering, ReserveringUitkomst
from production.services.winkelstand import winkelstand

logger = get_logger(__name__)

REDEN_OP = "Het brood ging net de deur uit terwijl je betaalde."


def verwerk_betaalde_reservering(order: Order, nu: datetime | None = None) -> bool:
    """``True``: activeer de order zoals altijd. ``False``: teruggestort, niet activeren.

    Geen reservering, of al eerder verwerkt: ``True`` en verder niets (gewone order).
    """
    # audit: geen gebruikersactie - Mollie-webhook; uitkomst staat op de reservering
    reservering = (
        OnlineReservering.objects.select_for_update()
        .filter(order=order, tenant=order.tenant)
        .first()
    )
    if reservering is None or reservering.uitkomst in (
        ReserveringUitkomst.BETAALD,
        ReserveringUitkomst.TERUGBETAALD,
    ):
        return True
    moment = nu or timezone.now()
    if _ligt_er_nog(order, reservering, moment):
        reservering.uitkomst = ReserveringUitkomst.BETAALD
        reservering.save(update_fields=["uitkomst"])
        logger.info("reservering_betaald", order_number=order.order_number)
        return True

    reservering.uitkomst = ReserveringUitkomst.TERUGBETAALD
    reservering.save(update_fields=["uitkomst"])
    resultaat = OrderCancelService().cancel(order, reason=REDEN_OP, refund=True, via="webhook")
    logger.warning(
        "reservering_betaald_maar_op",
        order_number=order.order_number,
        refunded=resultaat["refunded"],
        refund_error=resultaat["refund_error"],
    )
    return False


def _ligt_er_nog(order: Order, reservering: OnlineReservering, moment: datetime) -> bool:
    """Ligt er per brood genoeg voor deze order, de eigen vastlegging niet meegeteld?"""
    if order.pickup_location_id is not None:
        # Zelfde slot als het vastleggen: geen reservering of verkoop er tussendoor.
        PickupLocation.objects.select_for_update().filter(
            pk=order.pickup_location_id, tenant=order.tenant
        ).first()
    eigen: dict[int, int] = defaultdict(int)
    for rij in (
        order.lines.filter(product__isnull=False)
        .values("product_id")
        .annotate(aantal=Sum("quantity"))
    ):
        eigen[rij["product_id"]] += rij["aantal"]
    dag = order.pickup_date or timezone.localtime(moment).date()
    vrij = {regel.product_id: regel.vrij for regel in winkelstand(order.tenant, dag, nu=moment)}
    meegeteld = reservering.vast_tot > moment  # lopende vastlegging zit al in 'gereserveerd'
    for pk, aantal in eigen.items():
        beschikbaar = vrij.get(pk, 0) + (aantal if meegeteld else 0)
        if beschikbaar < aantal:
            return False
    return True
