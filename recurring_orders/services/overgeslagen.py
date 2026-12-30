"""Overgeslagen leveringen tellen niet als "volgende" (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_18).

`next_run_date` mag op een overgeslagen datum blijven staan: de generator schuift er pas
voorbij als hij die dag bereikt (COMMIT_13), en de agenda toont de dag tot dan als
"overgeslagen". Elke plek die "de volgende levering" noemt, vraagt het daarom hier.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import TYPE_CHECKING

from django.utils import timezone

from recurring_orders.schedule_helpers import calculate_next_run_date

if TYPE_CHECKING:
    from core.models import Tenant
    from recurring_orders.models import OrderSchedule

#: Zoveel overgeslagen leveringen achter elkaar slaan we hoogstens over.
_MAX_STAPPEN = 60


def overgeslagen_per_schedule(tenant: Tenant, schedule_ids: list[int]) -> dict[int, set[date]]:
    """Per vaste bestelling de komende overgeslagen datums. Eén query, binnen de tenant."""
    from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException

    uit: dict[int, set[date]] = defaultdict(set)
    rijen = (
        ScheduleRunException.objects.for_tenant(tenant)
        .filter(
            schedule_id__in=schedule_ids,
            soort=SOORT_OVERSLAAN,
            toegepast_op_order__isnull=True,
            run_date__gte=timezone.localdate(),
        )
        .values_list("schedule_id", "run_date")
    )
    for schedule_id, dag in rijen:
        uit[schedule_id].add(dag)
    return uit


#: Attribuut waarop `zet_overgeslagen` de dagen per schedule-object bewaart (per request).
_CACHE = "_overgeslagen_dagen"


def zet_overgeslagen(schedules: list[OrderSchedule], tenant: Tenant) -> None:
    """Haal de overgeslagen dagen voor een hele lijst in één query en bewaar ze per object.

    Daarna doen `overgeslagen_dagen` en alles wat erop leunt (volgende levering, extra's)
    geen query meer per kaart. Objecten die al gevuld zijn worden overgeslagen.
    """
    from recurring_orders.models import SOORT_OVERSLAAN

    vandaag = timezone.localdate()
    ontbreekt = []
    for schedule in schedules:
        if getattr(schedule, _CACHE, None) is not None:
            continue
        vooraf = getattr(schedule, "_prefetched_objects_cache", {}).get("run_exceptions")
        if vooraf is None:
            ontbreekt.append(schedule)
            continue
        # Geprefetcht (`prefetch_related("run_exceptions")`): geen eigen query.
        setattr(
            schedule,
            _CACHE,
            {
                u.run_date
                for u in vooraf
                if u.soort == SOORT_OVERSLAAN
                and u.toegepast_op_order_id is None
                and u.run_date >= vandaag
            },
        )
    if not ontbreekt:
        return
    per = overgeslagen_per_schedule(tenant, [s.pk for s in ontbreekt])
    for schedule in ontbreekt:
        setattr(schedule, _CACHE, per.get(schedule.pk, set()))


def overgeslagen_dagen(schedule: OrderSchedule) -> set[date]:
    """De komende overgeslagen datums van één vaste bestelling (uit de cache als die er is)."""
    cached: set[date] | None = getattr(schedule, _CACHE, None)
    if cached is not None:
        return cached
    return overgeslagen_per_schedule(schedule.tenant, [schedule.pk]).get(schedule.pk, set())


def volgende_niet_overgeslagen(
    schedule: OrderSchedule, vanaf: date, overgeslagen: set[date] | None = None
) -> date:
    """De eerste ritmedag vanaf `vanaf` die niet overgeslagen is (`vanaf` zelf telt mee).

    Contract: `vanaf` moet een ritmedag zijn (meestal `next_run_date`). Zonder lijst
    wordt die opgehaald (één query). Geen klok, geen mutatie.
    """
    dagen = overgeslagen_dagen(schedule) if overgeslagen is None else overgeslagen
    dag = vanaf
    for _ in range(_MAX_STAPPEN):
        if dag not in dagen:
            return dag
        dag = calculate_next_run_date(
            frequency=schedule.frequency,
            weekday_mask=list(schedule.weekday_mask or []),
            interval_days=schedule.interval_days,
            from_date=dag,
        )
    return dag
