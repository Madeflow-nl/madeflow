"""Waar het nieuwe ritme begint na een ritmewissel (keuze 3 okt 2026, 1a).

De bestelling die al klaarstaat blijft altijd op zijn dag; het nieuwe ritme begint
daarna, op de dag die de bakker of klant kiest, of anders op de eerste geldige dag
ná die bestelling. Vroeger rekende `update_frequency` vanaf vandaag: dat gaf bij
wekelijks de weekdag van vandaag, kon een week laten wegvallen of een tweede levering
in dezelfde week maken, en keek niet naar open dagen (koude blik ronde 3).

Een geldige eerste dag (koude blik ronde 4) valt na de pauze (anders pakt de cron
de afspraak nooit meer op), is geen dag waarop al een bestelling van deze afspraak
hoort (ook een overgeslagen), en doorstaat dezelfde toetsen als een gewone
datumwijziging: open, geen sluiting, binnen de besteltijd, capaciteit.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from django.utils import timezone

from recurring_orders.schedule_helpers import calculate_next_run_date

if TYPE_CHECKING:
    from recurring_orders.models import OrderSchedule

#: Zo vaak zoeken we verder naar een geldige dag voor we opgeven (ruim een jaar wekelijks).
_MAX_STAPPEN = 60

#: Tot zo ver vooruit toetsen we "nu bestelbaar" (besteltijd, sluitingen in het
#: bestelvenster). `available_dates` kijkt niet verder dan 90 dagen; verder weg
#: weigerde die toets elke dag, ook na een lange pauze (koude blik ronde 5).
_BESTELVENSTER_DAGEN = 90


class GeenStartdagError(ValueError):
    """Geen geldige eerste dag in het nieuwe ritme (gekozen dag ongeldig of niets past)."""


def laatste_klaarstaande_dag(schedule: OrderSchedule) -> date | None:
    """De laatste bezette dag van wat al klaarstaat, of None.

    Wat klaarstaat volgt `levering.klaarstaande_links` (echte leverdag vandaag of
    later, niet vervallen), dus ook een verzette bestelling waarvan de ritmedag al
    voorbij is. Bezet = leverdag én ritmedag: een verzette bestelling laat zijn
    oude ritmedag bezet (de cron zou daar op de idempotency-sleutel botsen).
    """
    from recurring_orders.services.levering import klaarstaande_links
    from recurring_orders.services.order_link import bezette_dagen

    dagen = [dag for link in klaarstaande_links(schedule) for dag in bezette_dagen(link)]
    return max(dagen) if dagen else None


def eerste_dag_nieuw_ritme(
    schedule: OrderSchedule,
    frequency: str,
    weekday_mask: list[int],
    interval_days: int | None,
    gekozen: date | None = None,
) -> date:
    """De eerste run in het nieuwe ritme. Muteert niets.

    Contract:
        - `gekozen`: na vandaag, na de pauze en na de laatste klaarstaande
          bestelling, bij vaste weekdagen op een gekozen weekdag, geen dag van een
          (overgeslagen) bestelling van deze afspraak, en door de gewone toetsen
          (`_toets`: open, sluiting, besteltijd, capaciteit). Anders
          `GeenStartdagError` of de fout van die toets, met een leesbare reden.
        - Zonder keuze, met iets klaar: de eerste geldige dag in het nieuwe ritme,
          gerekend vanaf de laatste bezette dag.
        - Zonder keuze en niets klaar: de geplande volgende keer als die in het
          nieuwe ritme past en geldig is, anders de eerste geldige dag in het
          ritme na vandaag (of na de pauze).
    """
    from recurring_orders.models import FREQUENCY_SPECIFIC_WEEKDAYS

    vandaag = timezone.localdate()
    laatste = laatste_klaarstaande_dag(schedule)
    pauze = (
        schedule.paused_until
        if schedule.paused_until and schedule.paused_until >= vandaag
        else None
    )
    bezet = _bezette_rundagen(schedule)

    if gekozen is not None:
        _toets_gekozen(schedule, gekozen, frequency, weekday_mask, laatste, pauze, bezet)
        return gekozen

    def volgende(van: date) -> date:
        return calculate_next_run_date(
            frequency=frequency,
            weekday_mask=weekday_mask,
            interval_days=interval_days,
            from_date=van,
        )

    def geldig(dag: date) -> bool:
        return _geldig(schedule, dag, vandaag, pauze, bezet)

    if laatste is not None:
        dag = volgende(laatste)
    else:
        gepland = schedule.next_run_date
        past = frequency != FREQUENCY_SPECIFIC_WEEKDAYS or gepland.weekday() in weekday_mask
        dag = gepland if past and geldig(gepland) else volgende(pauze or vandaag)
    for _ in range(_MAX_STAPPEN):
        if geldig(dag):
            return dag
        dag = volgende(dag)
    raise GeenStartdagError("In het nieuwe ritme is er geen dag waarop geleverd kan worden.")


def eerste_dag_na_hervatten(schedule: OrderSchedule) -> date:
    """De eerste levering als een gepauzeerde vaste bestelling nu hervat. Muteert niets.

    Contract: de eerste dag in het huidige ritme na vandaag (en na wat al
    klaarstaat) die dezelfde toetsen haalt als een nieuwe eerste dag (`_geldig`:
    niet bezet (ook niet overgeslagen), sleutel vrij, open, geen sluiting, besteltijd,
    capaciteit). De pauze
    telt niet mee: die heft de klant juist op. Ritmes met een vaste stap (wekelijks,
    tweewekelijks, interval, maandelijks) houden hun ankerdag: we tellen terug vanaf
    de geplande `next_run_date`. Nooit later dan die geplande dag; vindt hij niets,
    dan `GeenStartdagError`.
    """
    from recurring_orders.models import FREQUENCY_SPECIFIC_WEEKDAYS
    from recurring_orders.services.overgeslagen import overgeslagen_dagen

    vandaag = timezone.localdate()
    # Een overgeslagen dag (uitzondering) telt als bezet: anders brengt Hervat een
    # levering terug die de klant bewust oversloeg (koude blik F, 4 okt).
    bezet = _bezette_rundagen(schedule) | set(overgeslagen_dagen(schedule))
    gepland = schedule.next_run_date
    laatste = laatste_klaarstaande_dag(schedule)
    grens = max(vandaag, laatste) if laatste is not None else vandaag

    def volgende(van: date) -> date:
        return calculate_next_run_date(
            frequency=schedule.frequency,
            weekday_mask=list(schedule.weekday_mask or []),
            interval_days=schedule.interval_days,
            from_date=van,
        )

    if schedule.frequency == FREQUENCY_SPECIFIC_WEEKDAYS:
        dag = volgende(grens)
    else:
        dag = _vroegste_ankerdag(schedule, gepland, grens)
    for _ in range(_MAX_STAPPEN):
        if dag > gepland:
            break
        if _geldig(schedule, dag, vandaag, None, bezet):
            return dag
        dag = volgende(dag)
    if _geldig(schedule, gepland, vandaag, None, bezet):
        return gepland
    raise GeenStartdagError("Er is geen dag gevonden waarop je vaste bestelling weer kan beginnen.")


def _vroegste_ankerdag(schedule: OrderSchedule, gepland: date, grens: date) -> date:
    """Tel vanaf `gepland` in ritmestappen terug tot de eerste dag na `grens`."""
    from recurring_orders.models import FREQUENCY_MONTHLY

    dag = gepland
    for _ in range(_MAX_STAPPEN):
        if schedule.frequency == FREQUENCY_MONTHLY:
            vorige = _maand_terug(dag, gepland.day)
        else:
            stap = (
                calculate_next_run_date(
                    frequency=schedule.frequency,
                    weekday_mask=[],
                    interval_days=schedule.interval_days,
                    from_date=dag,
                )
                - dag
            )
            vorige = dag - stap
        if vorige <= grens:
            return dag
        dag = vorige
    return dag


def _maand_terug(dag: date, ankerdag: int) -> date:
    """Dezelfde ankerdag een maand eerder, afgekapt op de laatste dag van die maand."""
    import calendar

    jaar, maand = (dag.year, dag.month - 1) if dag.month > 1 else (dag.year - 1, 12)
    return date(jaar, maand, min(ankerdag, calendar.monthrange(jaar, maand)[1]))


def _geldig(
    schedule: OrderSchedule, dag: date, vandaag: date, pauze: date | None, bezet: set[date]
) -> bool:
    """Kan het ritme op `dag` beginnen? Na vandaag en de pauze, vrij, en door `_toets`."""
    if dag <= vandaag or (pauze is not None and dag <= pauze) or dag in bezet:
        return False
    if _sleutel_bezet(schedule, dag):
        return False
    try:
        _toets(schedule, dag)
    except _toetsfouten():
        return False
    return True


def _toets_gekozen(
    schedule: OrderSchedule,
    gekozen: date,
    frequency: str,
    weekday_mask: list[int],
    laatste: date | None,
    pauze: date | None,
    bezet: set[date],
) -> None:
    """Weiger een zelf gekozen eerste dag met een leesbare reden (zie `eerste_dag_nieuw_ritme`)."""
    from recurring_orders.models import FREQUENCY_SPECIFIC_WEEKDAYS
    from recurring_orders.services.levering_preview import dag_datum

    if gekozen <= timezone.localdate():
        raise GeenStartdagError("Kies een dag in de toekomst.")
    if pauze is not None and gekozen <= pauze:
        raise GeenStartdagError(
            f"Die dag valt in de pauze tot en met {dag_datum(pauze)}. Kies een dag erna."
        )
    if laatste is not None and gekozen <= laatste:
        raise GeenStartdagError(
            f"Kies een dag na de bestelling van {dag_datum(laatste)} die al klaarstaat."
        )
    if frequency == FREQUENCY_SPECIFIC_WEEKDAYS and gekozen.weekday() not in weekday_mask:
        raise GeenStartdagError("Die dag valt niet op een van de gekozen weekdagen.")
    if gekozen in bezet or _sleutel_bezet(schedule, gekozen):
        raise GeenStartdagError(
            f"Op {dag_datum(gekozen)} hoorde al een bestelling van deze afspraak. "
            "Kies een andere dag."
        )
    _toets(schedule, gekozen)


def _bezette_rundagen(schedule: OrderSchedule) -> set[date]:
    """Ritmedagen vanaf vandaag waarvoor al een bestelling bestond, ook overgeslagen.

    De generator maakt op zo'n dag niets (idempotency per run_date), dus daar
    beginnen zou een stille lege week geven (koude blik ronde 4, bevinding 4).
    """
    from recurring_orders.models import ScheduleOrderLink

    return set(
        ScheduleOrderLink.objects.filter(
            schedule=schedule, run_date__gte=timezone.localdate()
        ).values_list("run_date", flat=True)
    )


def _sleutel_bezet(schedule: OrderSchedule, dag: date) -> bool:
    """Bestaat er al een bestelling met de idempotency-sleutel van deze dag?

    Een verzette bestelling neemt zijn link mee naar de nieuwe dag, maar houdt de
    sleutel van zijn oude ritmedag; begint het nieuwe ritme daar, dan botst de cron
    elke run op de unieke sleutel en komt er niets (koude blik ronde 5, bevinding
    2; vault `verzetten-in-mijn-herhalingen-maakt-verlaten-ritmedag-vrij`).
    """
    from orders.models import Order
    from recurring_orders.services.generate import _build_idempotency_key

    return bool(
        Order.objects.for_tenant(schedule.tenant)
        .filter(idempotency_key=_build_idempotency_key(schedule.pk, dag))
        .exists()
    )


def _toetsfouten() -> tuple[type[Exception], ...]:
    from recurring_orders.services.template_edit import (
        CapacityExceededError,
        DateNotBookableError,
        LocationClosedOnDateError,
        TenantClosedOnDateError,
    )

    return (
        CapacityExceededError,
        DateNotBookableError,
        LocationClosedOnDateError,
        TenantClosedOnDateError,
        ValueError,
    )


def _toets(schedule: OrderSchedule, dag: date) -> None:
    """Dezelfde toetsen als een gewone datumwijziging (`update_next_run_date`).

    Open (afhaalpunt of tenantbreed), boekbaar (sluitingen, besteltijd) en
    capaciteit. De fouten zijn ValueErrors of de `template_edit`-fouten die de view
    al bij het veld `pickup_date` zet.
    """
    from recurring_orders.services.template_edit import (
        _validate_boekbaar,
        _validate_day_is_open,
        _validate_recurring_capacity,
    )

    template = schedule.template
    if template is None:
        return
    _validate_day_is_open(template, dag)
    if (dag - timezone.localdate()).days <= _BESTELVENSTER_DAGEN:
        _validate_boekbaar(template, dag)
        _toets_klantgrens(schedule, dag)
    _validate_recurring_capacity(template, dag)


def _toets_klantgrens(schedule: OrderSchedule, dag: date) -> None:
    """Weiger een dag waarvoor de besteltijd van de klant al voorbij is.

    `_validate_boekbaar` kent alleen de bakkerij-cutoff. Een klant met een langere
    besteltijd (prijscategorie, account; Salie: 3 dagen) zou zo een levering krijgen
    die de checkout weigert. Zelfde grens als `levering.wijzigen_tot_voor` (koude
    blik 4 okt, bevinding C).
    """
    from accounts.utils import account_for_customer
    from pricing.services import get_effective_cutoff
    from recurring_orders.services.levering import wijzigen_tot
    from recurring_orders.services.levering_preview import dag_datum
    from recurring_orders.services.template_edit import DateNotBookableError

    klant = schedule.customer
    grens = get_effective_cutoff(schedule.tenant, klant.price_category, account_for_customer(klant))
    tot = wijzigen_tot(dag, grens.cutoff_time, grens.order_cutoff_days)
    if tot is not None and timezone.now() >= tot:
        raise DateNotBookableError(
            f"Voor {dag_datum(dag)} is de besteltijd al voorbij. Kies een latere dag."
        )
