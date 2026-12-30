"""Uitzonderingen en weekdag-sets die niet meer kloppen ruimen we op (COMMIT_15).

Besluit (plan stap 9): een uitzondering vervalt niet stil. Schuift de datum, verandert het
ritme of komt er een pauze overheen, dan verdwijnt een uitzondering waarvan de datum geen
levering meer is, in dezelfde transactie, en de aanroeper noemt hem in de melding of mail.
Wat nog op de reeks valt blijft staan. Een uitzondering die al op een bestelling is
toegepast (`toegepast_op_order`) is historie en blijft.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING

from django.utils import timezone

from recurring_orders.models import (
    FREQUENCY_BIWEEKLY,
    FREQUENCY_SPECIFIC_WEEKDAYS,
    FREQUENCY_WEEKLY,
    SOORT_OVERSLAAN,
    ScheduleRunException,
    ScheduleTemplateLine,
)
from recurring_orders.schedule_helpers import calculate_next_run_date

if TYPE_CHECKING:
    from recurring_orders.models import OrderSchedule

#: Zo ver tellen we hoogstens vooruit langs de reeks (ruim een jaar wekelijks).
_MAX_STAPPEN = 400


@dataclass(frozen=True)
class Opgeruimd:
    """Wat er verviel: datums van uitzonderingen en weekdagen van weekdag-sets."""

    dagen: list[date] = field(default_factory=list)
    weekdagen: list[int] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.dagen or self.weekdagen)


def ruim_uitzonderingen_op(schedule: OrderSchedule) -> Opgeruimd:
    """Verwijder wat bij de huidige stand van de vaste bestelling niet meer hoort.

    Contract:
        - Een open uitzondering (niet toegepast, niet door de generator afgehandeld, datum
          vanaf vandaag) vervalt en wordt gemeld als zijn datum vóór `next_run_date` ligt,
          binnen een lopende pauze (`paused_until`), of niet op de reeks vanaf
          `next_run_date` (frequentie, weekdagen, interval). Uitzondering: een overgeslagen
          dag binnen de pauze blijft stil staan (hervatten brengt hem niet terug).
        - Voorbije uitzonderingen gaan stil weg; afgehandelde blijven stil staan.
        - `dagen` (wat de aanroeper meldt) bevat alleen eigen eenmalige keuzes: geen
          overgeslagen dagen en geen vastgezette `behoud`-dagen.
        - Een weekdag-set vervalt als die dag niet meer in het ritme zit: bij vaste
          weekdagen buiten `weekday_mask`, bij (twee)wekelijks een andere dag dan die
          van `next_run_date`. Bij maandelijks of een eigen interval blijft hij staan.
        - Tenant-veilig. Muteert alleen deze vaste bestelling; de aanroeper zorgt voor
          de transactie en noemt de uitkomst.
    """
    # audit: geen gebruikersactie - opruimstap binnen een wijziging die de aanroeper al logt
    vandaag = timezone.localdate()
    uitzonderingen = list(
        ScheduleRunException.objects.for_tenant(schedule.tenant).filter(
            schedule=schedule, toegepast_op_order__isnull=True
        )
    )
    # Voorbij of al door de generator afgehandeld: geen open keuze meer, stil weg
    # (voorbij) of stil laten staan (komt nog, telt als bezet bij hervatten).
    stil = [u for u in uitzonderingen if u.run_date < vandaag]
    weg = [
        u
        for u in uitzonderingen
        if u.run_date >= vandaag
        and u.afgehandeld_op is None
        and not _overslaan_in_pauze(schedule, u)
        and not _is_levering(schedule, u.run_date)
    ]
    if weg or stil:
        ScheduleRunException.objects.for_tenant(schedule.tenant).filter(
            pk__in=[u.pk for u in [*weg, *stil]]
        ).delete()

    weekdagen: list[int] = []
    toegestaan = _toegestane_weekdagen(schedule)
    if schedule.template is not None and toegestaan is not None:
        sets = ScheduleTemplateLine.objects.filter(
            template=schedule.template, weekday__isnull=False
        ).exclude(weekday__in=toegestaan)
        weekdagen = sorted(
            {int(d) for d in sets.values_list("weekday", flat=True) if d is not None}
        )
        sets.delete()
    # Alleen een eigen eenmalige keuze van de klant wordt gemeld; een overgeslagen dag die
    # geen levering meer is levert hoe dan ook niets, en een vastgezette (`behoud`) dag
    # koos de klant niet (koude blik ronde 2, bevinding 4 en 5).
    gemeld = [u for u in weg if u.soort != SOORT_OVERSLAAN and not u.behoud]
    return Opgeruimd(dagen=sorted(u.run_date for u in gemeld), weekdagen=weekdagen)


def _overslaan_in_pauze(schedule: OrderSchedule, uitzondering: ScheduleRunException) -> bool:
    """Een overgeslagen dag binnen de pauze blijft staan: hervat de klant eerder, dan
    blijft die dag overgeslagen (koude blik Fase B, bevinding 1)."""
    return (
        uitzondering.soort == SOORT_OVERSLAAN
        and schedule.paused_until is not None
        and uitzondering.run_date <= schedule.paused_until
    )


def _is_levering(schedule: OrderSchedule, dag: date) -> bool:
    if dag < schedule.next_run_date:
        return False
    if schedule.paused_until is not None and dag <= schedule.paused_until:
        return False
    stap = schedule.next_run_date
    for _ in range(_MAX_STAPPEN):
        if stap == dag:
            return True
        if stap > dag:
            return False
        stap = calculate_next_run_date(
            frequency=schedule.frequency,
            weekday_mask=list(schedule.weekday_mask or []),
            interval_days=schedule.interval_days,
            from_date=stap,
        )
    return False


def _toegestane_weekdagen(schedule: OrderSchedule) -> set[int] | None:
    if schedule.frequency == FREQUENCY_SPECIFIC_WEEKDAYS:
        return {int(d) for d in (schedule.weekday_mask or [])}
    if schedule.frequency in (FREQUENCY_WEEKLY, FREQUENCY_BIWEEKLY):
        return {schedule.next_run_date.weekday()}
    return None
