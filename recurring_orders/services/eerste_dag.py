"""De eerste dag van een nieuwe vaste bestelling: kan die echt (E2E Fase B, 5 okt 2026).

"Herhaal automatisch" stelde "morgen" voor en de service accepteerde elke dag. Zo ontstond op de
feature-server een vaste bestelling op dinsdag bij een winkel die op dinsdag dicht is, met een
product dat alleen op vrijdag en zaterdag te krijgen is: een afspraak die nooit levert. Deze module
toetst de eerste dag (en de vaste weekdagen) en stelt de eerste dag voor die wel kan. Eén pure kern
(`fout_eerste_dag_bij`) voor de bestelling, de checkout-buitendeur en het afrekenen. Leest alleen.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from django.utils import formats, translation

from recurring_orders.services.extra_open_day import extra_open_day_refusal

if TYPE_CHECKING:
    from orders.models import Order, PickupLocation

#: Zo ver kijken we vooruit voor een voorstel (vier weken: elke weekdag minstens vier keer).
_VOORUIT_DAGEN = 28
#: Zoveel ritmedagen proberen we bij het afrekenen voor we het opgeven.
_MAX_RITMESTAPPEN = 60


def fout_eerste_dag_bij(
    locatie: PickupLocation | None,
    producten: Iterable[Any],
    start_date: date,
    frequency: str,
    weekday_mask: list[int],
) -> str:
    """Waarom deze eerste dag (of vaste weekdag) niet kan, als hele zin; "" als het kan.

    Contract: `locatie` is het afhaalpunt (None bij bezorgen); dat moet open zijn
    (`PickupLocation.is_open_on`) op de eerste dag en bij vaste weekdagen op elk van die
    dagen, en geen van die dagen mag een extra open dag zijn (`extra_open_day_refusal`). Elk product moet op die dagen te krijgen zijn (`Product.is_available_on`).
    Verzendkosten tellen niet mee. Geen query als producten (met parent) al geladen zijn.
    """
    lijst = [p for p in producten if p is not None and not p.is_shipping_fee]
    for dag in _dagen_om_te_toetsen(start_date, frequency, weekday_mask):
        weigering = extra_open_day_refusal(locatie, dag)
        if weigering:
            return weigering
        if locatie is not None and not locatie.is_open_on(dag):
            return (
                f"Op {_weekdag(dag)} is {locatie.name} dicht. Kies een dag waarop je kunt afhalen."
            )
        for product in lijst:
            if not product.is_available_on(dag):
                return f"{product.name} is op {_weekdag(dag)} niet te krijgen. Kies een andere dag."
    return ""


def fout_eerste_dag(
    template_order: Order, start_date: date, frequency: str, weekday_mask: list[int]
) -> str:
    """`fout_eerste_dag_bij` voor de regels en het afhaalpunt van een bestaande bestelling."""
    locatie, producten = _bron(template_order)
    return fout_eerste_dag_bij(locatie, producten, start_date, frequency, weekday_mask)


def toets_eerste_dag(
    template_order: Order, start_date: date, frequency: str, weekday_mask: list[int]
) -> None:
    """Fail-closed variant van `fout_eerste_dag`: gooit `ScheduleValidationError`."""
    from recurring_orders.services.create import ScheduleValidationError

    fout = fout_eerste_dag(template_order, start_date, frequency, weekday_mask)
    if fout:
        raise ScheduleValidationError(fout)


def voorstel_eerste_dag(template_order: Order, vanaf: date) -> date | None:
    """De eerste dag vanaf `vanaf` waarop een wekelijkse vaste bestelling kan beginnen.

    Liefst op dezelfde weekdag als de bestelling waar hij van komt (de klant kent die dag);
    kan die weekdag niet, dan de eerste dag die wel kan. None als er binnen vier weken
    geen dag is: dan kiest de klant zelf en zegt de server waarom het niet kan. Eén keer
    laden, daarna geen query per dag.
    """
    locatie, producten = _bron(template_order)
    bron = template_order.fulfilment_date
    dagen = [vanaf + timedelta(days=i) for i in range(_VOORUIT_DAGEN)]
    if bron is not None:
        dagen.sort(key=lambda d: d.weekday() != bron.weekday())
    for dag in dagen:
        if not fout_eerste_dag_bij(locatie, producten, dag, "weekly", []):
            return dag
    return None


def vind_haalbare_ritmedag(
    template_order: Order,
    start: date,
    frequency: str,
    weekday_mask: list[int],
    interval_days: int | None,
) -> date | None:
    """`start` als die kan, anders de eerstvolgende dag in het ritme die wel kan; None als
    er binnen `_MAX_RITMESTAPPEN` ritmedagen geen enkele dag kan.

    Voor het afrekenen van een checkoutwens (koude blik 5 okt): schuift een late betaling
    de startdatum door naar een dag waarop het afhaalpunt dicht is, dan begint de betaalde
    wens op de volgende ritmedag die kan. Bij None wijst de aanroeper de wens af en meldt
    hij het de bakker (keuze 5 okt, 1a).
    """
    from recurring_orders.schedule_helpers import calculate_next_run_date

    locatie, producten = _bron(template_order)
    dag = start
    for _ in range(_MAX_RITMESTAPPEN):
        if not fout_eerste_dag_bij(locatie, producten, dag, frequency, weekday_mask):
            return dag
        dag = calculate_next_run_date(
            frequency=frequency,
            weekday_mask=list(weekday_mask),
            interval_days=interval_days,
            from_date=dag,
        )
    return None


def eerste_haalbare_ritmedag(
    template_order: Order,
    start: date,
    frequency: str,
    weekday_mask: list[int],
    interval_days: int | None,
) -> date:
    """`vind_haalbare_ritmedag`, met `start` als er geen dag kan."""
    dag = vind_haalbare_ritmedag(template_order, start, frequency, weekday_mask, interval_days)
    return dag if dag is not None else start


def _bron(template_order: Order) -> tuple[PickupLocation | None, list[Any]]:
    """Afhaalpunt (None bij bezorgen) en producten van de bestelling, in één query."""
    producten = [regel.product for regel in template_order.lines.select_related("product__parent")]
    locatie = template_order.pickup_location if template_order.fulfilment_type == "pickup" else None
    return locatie, producten


def _dagen_om_te_toetsen(start_date: date, frequency: str, weekday_mask: list[int]) -> list[date]:
    """De eerste dag, plus bij vaste weekdagen de eerste keer van elke weekdag daarna."""
    dagen = [start_date]
    if frequency == "specific_weekdays":
        for weekdag in sorted(set(weekday_mask)):
            verschil = (weekdag - start_date.weekday()) % 7
            dagen.append(start_date + timedelta(days=verschil))
    return dagen


def _weekdag(dag: date) -> str:
    with translation.override("nl"):
        return str(formats.date_format(dag, "l"))
