"""Stoppen en de bestellingen die al klaarstaan (PLAN_EENMALIG_IN_KLAARSTAANDE_BESTELLING, beslissing 6).

Wie stopt verwacht geen brood meer. Een klaarstaande bestelling die nog te wijzigen
is (vóór de cutoff) vervalt daarom mee, net als bij Pauzeer. Een bestelling die al
vastligt gaat nog door; de bevestiging zegt dat vooraf.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction

from recurring_orders.models import OrderSchedule, ScheduleExtraLine

if TYPE_CHECKING:
    from orders.models import Order


def klaarstaande_bij_stop(schedule: OrderSchedule) -> tuple[list[Order], list[Order]]:
    """(vervalt, gaat_door): de klaarstaande bestellingen vanaf vandaag, op afhaaldag.

    Zelfde grens als `template_edit.klaarstaande_afhalen`; vervallen orders tellen
    niet mee. "Vervalt" is wat `mag_vervallen` toelaat (te wijzigen, niet online betaald). Leest alleen.
    """
    from recurring_orders.services.levering import klaarstaande_links, mag_vervallen

    vervalt: list[Order] = []
    gaat_door: list[Order] = []
    # Op echte leverdag, ook een verzette bestelling met ritmedag in het verleden.
    for link in klaarstaande_links(schedule):
        (vervalt if mag_vervallen(link.order) else gaat_door).append(link.order)
    return vervalt, gaat_door


def annuleer_klaarstaande_bij_stop(schedule: OrderSchedule, actor_user: Any | None) -> int:
    """Annuleer bij Stoppen de klaarstaande bestellingen die nog te wijzigen zijn.

    Contract: per order onder een grendel opnieuw `can_edit`; geannuleerd zonder
    per-order-mail; extra's die erin zaten vervallen mee (stoppen ruimt extra's op);
    logt `recurring_order_cancelled_by_stop`. Vastliggende orders blijven staan.
    Returns het aantal geannuleerde orders.
    """
    from core.services.activity_log import log_activity
    from orders.models import Order as OrderModel
    from orders.services.order_cancel import OrderCancelService
    from recurring_orders.services.levering import mag_vervallen

    vervalt, _gaat_door = klaarstaande_bij_stop(schedule)
    geannuleerd = 0
    with transaction.atomic():
        for kandidaat in vervalt:
            order = (
                OrderModel.objects.for_tenant(schedule.tenant)
                .select_for_update()
                .filter(pk=kandidaat.pk, schedule_link__schedule=schedule)
                .first()
            )
            if order is None or not mag_vervallen(order):
                continue
            OrderCancelService().cancel(
                order, actor=actor_user, reason="Vaste bestelling gestopt", notify_customer=False
            )
            ScheduleExtraLine.objects.for_tenant(schedule.tenant).filter(
                schedule=schedule, consumed_order=order
            ).delete()
            log_activity(
                tenant=schedule.tenant,
                actor=actor_user,
                action="recurring_order_cancelled_by_stop",
                target_type="order",
                target_id=order.pk,
                target_label=order.order_number or "",
            )
            geannuleerd += 1
    return geannuleerd
