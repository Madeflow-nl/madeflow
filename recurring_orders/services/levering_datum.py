"""Eén levering van een vaste bestelling naar een andere dag (PLAN_LEVERING_ANDERE_DAG COMMIT_3).

De datum-tak van `levering_scope.wijzig_alleen_deze`; die houdt de grendel op de vaste
bestelling en logt. Klaarstaand: de bestelling verhuist (`update_pickup_date`). Gepland:
de bestelling komt er nu al, op de nieuwe dag (`maak_levering`), en de link houdt de
ritmedag bezet zodat de cron daar niets meer maakt. Het ritme zelf verandert nooit.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any, Literal

from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext

from core.logging import get_logger
from recurring_orders.services.levering_preview import dag_datum_taal
from recurring_orders.services.levering_scope import GeenLeveringError, LeveringUitkomst

if TYPE_CHECKING:
    from orders.models import Order, PickupLocation
    from recurring_orders.models import OrderSchedule

logger = get_logger(__name__)

#: Zoveel stappen volgen we het ritme hoogstens (ruim een jaar dagelijks).
_MAX_STAPPEN = 400


class NieuweDagError(GeenLeveringError):
    """Op de gekozen nieuwe dag kan deze levering niet; `str()` is voor de klant."""


def toets_nieuwe_datum(run_date: date, nieuwe_datum: date | None) -> date:
    """De vorm van de keuze: er is een dag, na vandaag, en een andere dan nu."""
    if nieuwe_datum is None or nieuwe_datum <= timezone.localdate():
        raise NieuweDagError(gettext("Kies een dag na vandaag."))
    if nieuwe_datum == run_date:
        raise NieuweDagError(gettext("Kies een andere dag dan de huidige."))
    return nieuwe_datum


def verzet_klaarstaande(
    schedule: OrderSchedule,
    order: Order,
    run_date: date,
    nieuwe_datum: date,
    actor_user: Any | None,
    actor_type: str,
    samenvoegen: bool | None = None,
) -> LeveringUitkomst:
    """Zet de klaarstaande bestelling op `nieuwe_datum`.

    Contract: de aanroeper vergrendelde en toetste `order` (te wijzigen, niet betaald).
    Het afhaalpunt is dat van de bestelling. Weigert met `NieuweDagError`; klantmail en
    audit volgen `update_pickup_date`. Staat er op `nieuwe_datum` een losse bestelling,
    dan beslist `samenvoegen` (`levering_samenvoegen.kies_bij_losse`).
    """
    from orders.services.capacity_error import klant_tekst
    from orders.services.order_pickup_edit import update_pickup_date
    from recurring_orders.services.levering_samenvoegen import (
        kies_bij_losse,
        voeg_klaarstaande_samen,
    )

    _toets_nieuwe_dag(schedule, order.pickup_location, nieuwe_datum)
    losse = kies_bij_losse(schedule, order.pickup_location, nieuwe_datum, samenvoegen)
    if losse is not None:
        erbij = voeg_klaarstaande_samen(schedule, order, run_date, losse, actor_user, actor_type)
        return _samen_uitkomst(run_date, "klaarstaand", nieuwe_datum, erbij)
    try:
        update_pickup_date(
            order, nieuwe_datum, schedule.tenant, actor_user=actor_user, actor_type=actor_type
        )
    except ValueError as exc:
        raise NieuweDagError(klant_tekst(exc)) from exc
    return LeveringUitkomst(
        run_date=run_date,
        soort="klaarstaand",
        actie="datum",
        order=order,
        nieuwe_datum=nieuwe_datum,
    )


def verzet_geplande(
    schedule: OrderSchedule,
    run_date: date,
    nieuwe_datum: date,
    *,
    samenvoegen: bool | None = None,
    actor_user: Any | None = None,
    actor_type: str = "customer",
) -> LeveringUitkomst:
    """Maak de levering van ritmedag `run_date` nu, te leveren op `nieuwe_datum`.

    Contract:
        - `run_date` is een komende ritmedag. Hij mag dicht zijn, ook als de cron de vaste
          bestelling al voorbij die sluiting schoof; een overgeslagen dag mag niet.
        - Een herhaalde aanroep met dezelfde dagen geeft dezelfde bestelling, zonder mail.
          Is de levering van die ritmedag al vervallen of elders heen: `GeenLeveringError`.
        - Alles of niets: past een eenmalig gewijzigde levering niet helemaal op de nieuwe
          dag, dan weigert hij, en er verandert niets. Zelfde prijs, betaalweg en
          capaciteitstoets als de cron.
        - Een open extra gaat alleen mee als hij bij deze ritmedag hoorde.
        - Was dit de volgende keer, dan schuift `next_run_date` meteen door.
        - Staat er op `nieuwe_datum` een losse bestelling: `samenvoegen` beslist (COMMIT_8).
          Samengevoegd geeft een herhaalde aanroep dezelfde losse bestelling terug.
    """
    from orders.services.capacity_error import CapacityError, klant_tekst
    from recurring_orders.models import ScheduleOrderLink
    from recurring_orders.services.extra_lines import extra_gaat_mee_met
    from recurring_orders.services.generate import _advance_past, plan_klaar_mail
    from recurring_orders.services.levering_maken import maak_levering
    from recurring_orders.services.order_link import VERVALLEN_ORDER_STATUSSEN, afhaaldag

    link = (
        ScheduleOrderLink.objects.filter(schedule=schedule, run_date=run_date)
        .select_related("order")
        .first()
    )
    if link is not None:
        if link.order.status in VERVALLEN_ORDER_STATUSSEN or afhaaldag(link) != nieuwe_datum:
            raise GeenLeveringError(_niet_te_verzetten())
        return _gepland_uitkomst(run_date, nieuwe_datum, link.order)
    al_erbij = _al_samengevoegd(schedule, run_date, nieuwe_datum)
    if al_erbij is not None:
        return _samen_uitkomst(run_date, "gepland", nieuwe_datum, al_erbij)

    _toets_ritmedag(schedule, run_date)
    locatie = schedule.template.pickup_location if schedule.template else None
    _toets_nieuwe_dag(schedule, locatie, nieuwe_datum)
    from recurring_orders.services.levering_samenvoegen import (
        kies_bij_losse,
        voeg_geplande_samen,
    )

    losse = kies_bij_losse(schedule, locatie, nieuwe_datum, samenvoegen)
    if losse is not None:
        erbij = voeg_geplande_samen(schedule, run_date, losse, actor_user, actor_type)
        return _samen_uitkomst(run_date, "gepland", nieuwe_datum, erbij)
    try:
        gemaakt = maak_levering(
            schedule,
            run_date,
            nieuwe_datum,
            met_extras=extra_gaat_mee_met(schedule) == run_date,
        )
    except CapacityError as exc:
        raise NieuweDagError(klant_tekst(exc)) from exc
    except (ValueError, ValidationError) as exc:
        logger.warning("levering_andere_dag_geweigerd", schedule_id=schedule.pk, reden=str(exc))
        raise NieuweDagError(_niet_bestelbaar(nieuwe_datum)) from exc
    order = gemaakt.order
    if order is None:
        raise NieuweDagError(_niet_te_verzetten())
    if order.run_exceptions.exclude(niet_ingepland=[]).exists():
        raise NieuweDagError(_vol(nieuwe_datum))
    if schedule.next_run_date == run_date:
        _advance_past(schedule, run_date)
    plan_klaar_mail(schedule, order, run_date)
    return _gepland_uitkomst(run_date, nieuwe_datum, order)


def _gepland_uitkomst(run_date: date, nieuwe_datum: date, order: Order) -> LeveringUitkomst:
    return LeveringUitkomst(
        run_date=run_date, soort="gepland", actie="datum", order=order, nieuwe_datum=nieuwe_datum
    )


def _samen_uitkomst(
    run_date: date, soort: Literal["klaarstaand", "gepland"], nieuwe_datum: date, order: Order
) -> LeveringUitkomst:
    return LeveringUitkomst(
        run_date=run_date,
        soort=soort,
        actie="datum",
        order=order,
        nieuwe_datum=nieuwe_datum,
        samengevoegd=True,
    )


def _al_samengevoegd(schedule: OrderSchedule, run_date: date, dag: date) -> Order | None:
    """Ging deze levering al bij een losse bestelling op `dag`? Dan die bestelling.

    `run_date` is de ritmedag, of de leverdag van een klaarstaande bestelling die eerder verzet
    was en daarna samengevoegd: de uitzondering staat dan op de ritmedag uit haar link.
    """
    from recurring_orders.models import ScheduleOrderLink, ScheduleRunException

    ritmedagen = {run_date} | set(
        ScheduleOrderLink.objects.filter(
            schedule=schedule, order__pickup_date=run_date
        ).values_list("run_date", flat=True)
    )
    uitzondering = (
        ScheduleRunException.objects.for_tenant(schedule.tenant)
        .filter(schedule=schedule, run_date__in=ritmedagen, samengevoegd_met__pickup_date=dag)
        .select_related("samengevoegd_met")
        .first()
    )
    return uitzondering.samengevoegd_met if uitzondering is not None else None


def _toets_ritmedag(schedule: OrderSchedule, dag: date) -> None:
    """Is `dag` een levering die de klant nog mag verzetten? Zie `verzet_geplande`."""
    from announcements.services import blocking_period_end_for
    from recurring_orders.services.ritme_start import _toets_klantgrens
    from recurring_orders.services.uitzondering_opruimen import _is_levering

    locatie = schedule.template.pickup_location if schedule.template else None
    gesloten = blocking_period_end_for(schedule.tenant, locatie, dag) is not None
    komt = _is_levering(schedule, dag) or (gesloten and _voorbij_geschoven(schedule, dag))
    if dag <= timezone.localdate() or not komt or _overgeslagen(schedule, dag):
        raise GeenLeveringError(gettext("Op die dag is er geen levering van je vaste bestelling."))
    # Voor een dichte dag wordt niets gebakken; dan telt alleen de besteltijd van de nieuwe dag.
    if not gesloten:
        _toets_klantgrens(schedule, dag)


def _voorbij_geschoven(schedule: OrderSchedule, dag: date) -> bool:
    """Schoof `closure_shift` de vaste bestelling al voorbij deze ritmedag?"""
    if schedule.paused_until is not None and dag <= schedule.paused_until:
        return False
    return schedule.start_date <= dag < schedule.next_run_date and komt_uit_op(
        schedule, dag, schedule.next_run_date
    )


def komt_uit_op(schedule: OrderSchedule, dag: date, begin: date) -> bool:
    """Komt het ritme vanaf `dag` precies op `begin` uit? Ook voor de klantagenda."""
    from recurring_orders.schedule_helpers import calculate_next_run_date

    stap = dag
    for _ in range(_MAX_STAPPEN):
        stap = calculate_next_run_date(
            frequency=schedule.frequency,
            weekday_mask=list(schedule.weekday_mask or []),
            interval_days=schedule.interval_days,
            from_date=stap,
        )
        if stap >= begin:
            return stap == begin
    return False


def _toets_nieuwe_dag(schedule: OrderSchedule, locatie: PickupLocation | None, dag: date) -> None:
    """Open, vrij en nog te bestellen voor deze klant? Capaciteit toetst het maken zelf.

    Een extra open dag mag hier wel: het gaat om één levering, niet om het ritme.
    """
    from announcements.services import blocking_period_end_for
    from orders.services.available_dates import is_pickup_date_available
    from pricing.services import get_effective_cutoff
    from recurring_orders.services.order_link import levering_op
    from recurring_orders.services.ritme_start import _toets_klantgrens
    from recurring_orders.services.template_edit import DateNotBookableError

    tenant = schedule.tenant
    if blocking_period_end_for(tenant, locatie, dag) is not None or (
        locatie is not None and not locatie.is_open_on(dag)
    ):
        raise NieuweDagError(
            gettext("Op %(dag)s zijn we dicht. Kies een andere dag.") % {"dag": dag_datum_taal(dag)}
        )
    if schedule.paused_until is not None and dag <= schedule.paused_until:
        raise NieuweDagError(
            gettext("Op %(dag)s staat je vaste bestelling op pauze. Kies een andere dag.")
            % {"dag": dag_datum_taal(dag)}
        )
    if levering_op(schedule, dag) or _geplande_levering_op(schedule, dag):
        raise NieuweDagError(
            gettext("Op %(dag)s heb je al een bestelling. Kies een andere dag.")
            % {"dag": dag_datum_taal(dag)}
        )
    grens = get_effective_cutoff(tenant)
    if not is_pickup_date_available(
        dag, locatie, tenant, grens.cutoff_time, grens.order_cutoff_days
    ):
        raise NieuweDagError(_niet_bestelbaar(dag))
    try:
        _toets_klantgrens(schedule, dag)
    except DateNotBookableError as exc:
        raise NieuweDagError(_niet_bestelbaar(dag)) from exc


def _geplande_levering_op(schedule: OrderSchedule, dag: date) -> bool:
    """Maakt de cron op `dag` nog een eigen levering (niet gedekt, niet overgeslagen)?"""
    from recurring_orders.services.order_link import dag_is_gedekt
    from recurring_orders.services.uitzondering_opruimen import _is_levering

    return (
        _is_levering(schedule, dag)
        and not _overgeslagen(schedule, dag)
        and not dag_is_gedekt(schedule, dag)
    )


def _overgeslagen(schedule: OrderSchedule, dag: date) -> bool:
    """Vers uit de database, niet de waarde die een scherm op het object bewaarde."""
    from recurring_orders.services.overgeslagen import overgeslagen_per_schedule

    return dag in overgeslagen_per_schedule(schedule.tenant, [schedule.pk])[schedule.pk]


def _niet_bestelbaar(dag: date) -> str:
    return gettext("Voor %(dag)s kun je nu niet bestellen. Kies een andere dag.") % {
        "dag": dag_datum_taal(dag)
    }


def _vol(dag: date) -> str:
    return gettext("Op %(dag)s past je bestelling er niet meer bij. Kies een andere dag.") % {
        "dag": dag_datum_taal(dag)
    }


def _niet_te_verzetten() -> str:
    return gettext("Deze levering is niet meer te verzetten. Neem contact op met de bakkerij.")
