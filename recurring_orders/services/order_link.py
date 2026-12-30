"""Welke dagen een herhaling al gedekt heeft: de ritmedag én de echte afhaaldag.

`ScheduleOrderLink.run_date` is de ritmedag waarvoor de bestelling gemaakt is.
Daar hangt ook de idempotency-sleutel van de bestelling aan. Verzet de bakker,
de balie of de klant op de wijzigpagina die bestelling, dan blijft de link op die
ritmedag staan (die dag is verbruikt) en ligt de levering op de datum van de
bestelling zelf. Beide dagen zijn dus bezet.

Beslissing 21 sep 2026: een bestelling die naar een andere ritmedag
verzet wordt, dekt ook die dag. De klant krijgt één levering, niet twee.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import Q

from recurring_orders.models import ScheduleOrderLink

if TYPE_CHECKING:
    from datetime import date

    from orders.models import Order
    from recurring_orders.models import OrderSchedule

#: Een bestelling in een van deze toestanden is geen levering meer. De
#: `ScheduleOrderLink` blijft bestaan (die wordt nergens opgeruimd), maar de
#: afhaal die erbij hoorde gaat niet door. Zo'n link mag het verzetten dus niet
#: blokkeren, anders schuift de afspraak over een periode heen waarin de klant
#: juist niets krijgt. Kwam boven bij een sluiting: `closure_cancel` annuleert de
#: klaarstaande bestelling en laat de link staan. `refunded` hoort er ook bij, net
#: als in `mandate_confirm`: het geld is terug, er wordt niet gebakken.
VERVALLEN_ORDER_STATUSSEN = frozenset({"cancelled", "failed", "refunded"})


def afhaaldag(link: ScheduleOrderLink) -> date:
    """De dag waarop de bestelling van deze link echt geleverd wordt."""
    return link.order.fulfilment_date or link.run_date


def bezette_dagen(link: ScheduleOrderLink) -> set[date]:
    """De ritmedag van de link plus de echte afhaaldag van zijn bestelling."""
    return {link.run_date, afhaaldag(link)}


def dag_is_gedekt(schedule: OrderSchedule, dag: date) -> bool:
    """Staat er voor deze herhaling op `dag` al iets, zodat de cron niets maakt?

    Waarheids-contract:
    - Een link met `run_date == dag` dekt de dag, ongeacht de status van de
      bestelling: de idempotency-sleutel van die dag is verbruikt.
    - Een levende bestelling van deze herhaling die op `dag` geleverd wordt
      (verzet door bakker, balie of klant) dekt de dag ook.
    - Een vervallen bestelling die naar `dag` verzet was, dekt niets.
    """
    links = ScheduleOrderLink.objects.filter(schedule=schedule)
    if links.filter(run_date=dag).exists():
        return True
    return (
        links.exclude(order__status__in=VERVALLEN_ORDER_STATUSSEN)
        .filter(Q(order__pickup_date=dag) | Q(order__delivery_date=dag))
        .exists()
    )


def levering_op(schedule: OrderSchedule, dag: date) -> bool:
    """Wordt er op `dag` een levende bestelling van deze herhaling geleverd?

    Anders dan `dag_is_gedekt` telt een ritmedag waarvan de bestelling verviel of naar een
    andere dag ging hier niet: de klant krijgt er dan niets.
    """
    return (
        ScheduleOrderLink.objects.filter(schedule=schedule)
        .exclude(order__status__in=VERVALLEN_ORDER_STATUSSEN)
        .filter(Q(order__pickup_date=dag) | Q(order__delivery_date=dag))
        .exists()
    )


def andere_levering_op(order: Order, dag: date) -> Order | None:
    """Een andere levende bestelling van dezelfde herhaling die op `dag` geleverd wordt.

    Voor de voordeur van het verzetten: wie een herhaalbestelling naar zo'n dag
    zet, krijgt twee keer hetzelfde brood en twee keer de rekening (koude blik
    21 sep 2026, balie op de afhaaldag zelf). Geen herhaling: None.
    """
    link = ScheduleOrderLink.objects.filter(order=order).first()
    if link is None:
        return None
    ander = (
        ScheduleOrderLink.objects.filter(schedule_id=link.schedule_id)
        .exclude(order=order)
        .exclude(order__status__in=VERVALLEN_ORDER_STATUSSEN)
        .filter(Q(order__pickup_date=dag) | Q(order__delivery_date=dag))
        .select_related("order")
        .first()
    )
    return ander.order if ander is not None else None


def dubbele_levering_melding(ander: Order, dag: date) -> str:
    """De zin die de bakker of klant leest; één tekst voor alle drie de lagen."""
    return (
        f"Op {dag.strftime('%d-%m-%Y')} staat al een bestelling van deze vaste "
        f"bestelling ({ander.order_number}). Kies een andere datum."
    )
