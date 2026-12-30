"""Welke regels gelden voor één leverdatum van een vaste bestelling: de enige bron.

Fase B van PLAN_HERHAALBESTELLING_BEGRIJPELIJK. Drie bronnen, in deze volgorde:

1. Een uitzondering op die datum (`ScheduleRunException`): `afwijkend` geeft zijn eigen
   regels, `overslaan` geeft geen regels.
2. Regels voor die weekdag (`ScheduleTemplateLine.weekday`), als de vaste bestelling
   voor die dag een eigen set heeft.
3. De gedeelde regels (`weekday` leeg).

De ~17 lezers van template-regels gaan in COMMIT_11/12 hierdoorheen; deze module leest
alleen en muteert niets.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from datetime import date

    from products.models import Product
    from recurring_orders.models import OrderSchedule

Bron = Literal["afwijkend", "overslaan", "weekdag", "gedeeld", "geen"]


@dataclass(frozen=True)
class UitzonderingRegel:
    """Een regel uit een uitzondering, met dezelfde attributen als `ScheduleTemplateLine`.

    Duck-type zoals `ScheduleExtraLine`, zodat prijs- en orderlogica beide soorten
    regels zonder onderscheid kunnen lezen. `pk` is None: er is geen template-regel.
    """

    product: Product
    quantity: int
    selected_options: list[dict[str, Any]] = field(default_factory=list)
    custom_text: str | None = None
    pk: None = None

    @property
    def product_id(self) -> int:
        return int(self.product.pk)


@dataclass(frozen=True)
class RegelsVoor:
    """Uitkomst van `regels_voor`: de regels plus waar ze vandaan kwamen."""

    bron: Bron
    # ScheduleTemplateLine of UitzonderingRegel (zelfde attributen).
    regels: list[Any]
    # De uitzondering zelf bij bron "afwijkend" of "overslaan", anders None.
    uitzondering: Any = None

    @property
    def overgeslagen(self) -> bool:
        return self.bron == "overslaan"


def regels_voor(schedule: OrderSchedule, run_date: date) -> RegelsVoor:
    """De regels die op `run_date` voor deze vaste bestelling gelden.

    Contract: uitzondering (afwijkend of overslaan) gaat voor de weekdag-set, die gaat
    voor de gedeelde regels. Een weekdag-set telt pas als er voor die weekdag minstens
    één regel is; anders de gedeelde regels. Zonder template: bron "geen", geen regels.
    Tenant-veilig: de uitzondering wordt binnen de tenant van de vaste bestelling
    gezocht, de producten van een uitzondering ook. Twee tot drie queries.
    """
    from products.models import Product
    from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException

    uitzondering = (
        ScheduleRunException.objects.for_tenant(schedule.tenant)
        .filter(schedule=schedule, run_date=run_date)
        .first()
    )
    if uitzondering is not None:
        if uitzondering.soort == SOORT_OVERSLAAN:
            return RegelsVoor(bron="overslaan", regels=[], uitzondering=uitzondering)
        ids = [regel["product_id"] for regel in uitzondering.regels]
        producten = Product.objects.for_tenant(schedule.tenant).in_bulk(ids)
        return RegelsVoor(
            bron="afwijkend",
            uitzondering=uitzondering,
            regels=[
                UitzonderingRegel(
                    product=producten[regel["product_id"]],
                    quantity=int(regel["quantity"]),
                    selected_options=list(regel.get("selected_options") or []),
                    custom_text=regel.get("custom_text"),
                )
                for regel in uitzondering.regels
                if regel["product_id"] in producten
            ],
        )

    template = schedule.template
    if template is None:
        return RegelsVoor(bron="geen", regels=[])
    return vaste_regels_voor(template.lines.select_related("product").order_by("id"), run_date)


def vaste_regels_voor(regels: Iterable[Any], run_date: date) -> RegelsVoor:
    """De regels van de vaste bestelling zelf op `run_date`, zonder uitzonderingen.

    Contract: de weekdag-set van die dag als die minstens één regel heeft, anders de
    gedeelde regels (`weekday` leeg). Filtert in Python op de meegegeven regels
    (bijvoorbeeld `template.lines.all()` met prefetch), dus geen eigen query.
    """
    alle = list(regels)
    weekdag = [regel for regel in alle if regel.weekday == run_date.weekday()]
    if weekdag:
        return RegelsVoor(bron="weekdag", regels=weekdag)
    return RegelsVoor(bron="gedeeld", regels=alleen_gedeeld(alle))


def alleen_gedeeld(regels: Iterable[Any]) -> list[Any]:
    """De gedeelde regels (`weekday` leeg): wat "de vaste bestelling" als geheel is.

    Voor schermen en mails over de afspraak zelf (kaart, wijzigformulier, bewerken).
    Weekdag-sets horen daar niet in; zo kan het gewone wijzigpad een weekdag-set nooit
    stil overschrijven of wissen. Filtert in Python, geen eigen query.
    """
    return [regel for regel in regels if regel.weekday is None]


_WEEKDAG = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]


def weekdagen_met_set(regels: Iterable[Any]) -> list[int]:
    """De weekdagen met een eigen set, gesorteerd. Geen query op voorgeladen regels."""
    return sorted({int(r.weekday) for r in regels if r.weekday is not None})


def geheel_bron(schedule: OrderSchedule, regels: Iterable[Any]) -> list[Any]:
    """De regels die "de vaste bestelling als geheel" voorstellen, om te tonen en te wijzigen.

    Contract: de gedeelde regels, behalve als elke dag van het ritme een eigen set heeft;
    dan gelden de gedeelde regels op geen enkele dag en is de set van de volgende levering
    het vertrekpunt (koude blik Fase B ronde 2, bevinding 2). Geen query.
    """
    alle = list(regels)
    dagen = (
        {int(d) for d in schedule.weekday_mask or []}
        if schedule.frequency == "specific_weekdays"
        else set()
    )
    if dagen and dagen <= set(weekdagen_met_set(alle)):
        return list(vaste_regels_voor(alle, schedule.volgende_levering).regels)
    return alleen_gedeeld(alle)


def dagsets_hint(schedule: OrderSchedule, regels: Iterable[Any]) -> str:
    """De waarschuwing bij het wijzigen van het geheel als er sets per weekdag zijn, of "".

    Eén zin voor klant en bakker: wat je opslaat geldt voor al je dagen (bevinding 3).
    Noemt alleen de sets die vervallen: heeft elke dag een set, dan wordt die van de
    volgende levering het geheel (`geheel_bron`) en vervalt die niet (ronde 3, 4).
    """
    alle = list(regels)
    bron = geheel_bron(schedule, alle)
    blijft = bron[0].weekday if bron and bron[0].weekday is not None else None
    dagen = [_WEEKDAG[d] for d in weekdagen_met_set(alle) if 0 <= d <= 6 and d != blijft]
    if not dagen:
        return ""
    lijst = dagen[0] if len(dagen) == 1 else ", ".join(dagen[:-1]) + " en " + dagen[-1]
    return (
        f"Op {lijst} staat een aparte bestelling. Wat je hier opslaat geldt voor al je "
        "dagen; die aparte bestelling vervalt dan."
    )
