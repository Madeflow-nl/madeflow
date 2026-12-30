"""Previews voor de bevestigingen van Sla over, Pauzeer en Stoppen: orderkaart en inhoud.

Dezelfde inhoud als de kaart in Mijn bestellingen (`shop/account/_order_card.html`):
dag en datum, "overmorgen", afhaalpunt, bestelnummer, bedrag, status, betaalwijze
en de regels met "eenmalig" erbij. Alleen lezen; de bevestiging toont het, de
server beslist bij de klik opnieuw (PLAN_EENMALIG_IN_KLAARSTAANDE_BESTELLING,
beslissing 4: variant 1).
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import get_language, pgettext
from django.utils.translation import override as translation_override

from recurring_orders.services.levering import al_betaald

if TYPE_CHECKING:
    from orders.models import Order
    from recurring_orders.models import OrderSchedule


def dag_datum(value: date) -> str:
    """Datum als "donderdag 01 oktober": dag voluit, dag van de maand met voorloopnul."""
    with translation_override("nl"):
        return str(date_format(value, "l d F"))


#: Datum voluit per taal voor een klantmelding (61T010); NL blijft `dag_datum`.
_DAG_DATUM_FORMAAT = {"en": "l j F", "de": "l, j. F", "fr": "l j F"}


def dag_datum_taal(value: date) -> str:
    """Als `dag_datum`, maar in de actieve taal ("Thursday 1 October"); NL exact `dag_datum`.

    Alleen voor teksten die zelf al vertaald zijn; mails en de nog Nederlandse previews houden
    `dag_datum`.
    """
    formaat = _DAG_DATUM_FORMAAT.get((get_language() or "nl")[:2])
    return str(date_format(value, formaat)) if formaat else dag_datum(value)


def _bedrag(value: Any) -> str:
    return f"{value:.2f}".replace(".", ",")


def order_kaart(order: Order, *, incl_vat: bool = True) -> dict[str, Any]:
    """Alles wat de orderkaart in een bevestiging toont, als platte dict.

    Contract: bedragen incl of excl btw zoals de kaart van de klant; "eenmalig"
    op regels waar een extra in zit (`ScheduleExtraLine.consumed_order_line`), met
    `eenmalig_deel` = hoeveel stuks van die regel eenmalig zijn (een extra die met
    een vaste regel is samengevoegd telt maar voor een deel).
    Tenant-veilig: leest alleen deze order en zijn eigen regels.
    """
    from core.templatetags.core_tags import bedrag as bedrag_taal
    from recurring_orders.models import ScheduleExtraLine
    from shop.services.klant_status import klant_statuslabel
    from shop.templatetags.relative_date import relative_label_text

    dag = order.fulfilment_date
    eenmalig: dict[int, int] = {}
    for regel_id, aantal in (
        ScheduleExtraLine.objects.for_tenant(order.tenant)
        .filter(consumed_order=order, consumed_order_line__isnull=False)
        .values_list("consumed_order_line_id", "quantity")
    ):
        eenmalig[regel_id] = eenmalig.get(regel_id, 0) + aantal
    regels = []
    for regel in order.lines.select_related("product").order_by("id"):
        naam = regel.product.name if regel.product else (regel.line_description or "")
        bedrag = regel.line_total_incl_vat if incl_vat else regel.total_price
        regels.append(
            {
                "quantity": regel.quantity,
                "name": naam,
                "bedrag": _bedrag(bedrag),
                "bedrag_tekst": bedrag_taal(bedrag),
                "image_url": (regel.product.image_small_url or "") if regel.product else "",
                "eenmalig": regel.pk in eenmalig,
                "eenmalig_deel": min(eenmalig.get(regel.pk, 0), int(regel.quantity)),
            }
        )
    locatie = order.pickup_location.name if order.pickup_location else ""
    totaal = order.total_incl_vat if incl_vat else order.total_excl_vat
    datum_tekst = dag_datum_taal(dag) if dag else ""
    return {
        "order_number": order.order_number or "",
        "datum": dag.isoformat() if dag else "",
        # Dag, datum, label en bedrag in de taal van de klant (61T012); NL ongewijzigd.
        "datum_tekst": datum_tekst[:1].upper() + datum_tekst[1:],
        "relatief": relative_label_text(dag, timezone.localdate()) if dag else "",
        "locatie_label": (
            pgettext("orderkaart", "Bezorgen op")
            if order.fulfilment_type == "delivery"
            else pgettext("orderkaart", "Afhalen bij")
        ),
        "locatie": locatie,
        "bedrag": _bedrag(totaal),
        "bedrag_tekst": bedrag_taal(totaal),
        "status": klant_statuslabel(order),
        "status_code": order.status,
        "online_betaald": al_betaald(order),
        "betaalwijze": order.get_payment_method_display(),
        "regels": regels,
    }


def skip_preview(schedule: OrderSchedule, *, incl_vat: bool = True) -> dict[str, Any]:
    """De inhoud van de Sla-over-bevestiging (E1/E2/E3). Leest alleen.

    E1 "klaarstaand": orderkaart van de bestelling die vervalt, extra's die
    meeschuiven, volgende afhaal. E2 "vast": orderkaart die vastligt, de run die
    je wel kunt overslaan en de afhaal daarna. E3: alleen de geplande run.
    """
    from recurring_orders.models import ScheduleExtraLine
    from recurring_orders.services.skip_levering import bepaal_skip

    doel = bepaal_skip(schedule)
    kaart_order = doel.vast or doel.order
    wijzigen_tot = doel.levering.wijzigen_tot
    extras: list[dict[str, Any]] = []
    if doel.order is not None:
        extras = [
            {"quantity": e.quantity, "name": e.product.name}
            for e in ScheduleExtraLine.objects.for_tenant(schedule.tenant)
            .filter(consumed_order=doel.order)
            .select_related("product")
        ]
    return {
        "soort": "vast" if doel.vast is not None else ("klaarstaand" if doel.order else "run"),
        "datum": doel.datum.isoformat(),
        # Dagen in de taal van de klant (61T013, `wijzigen_tot_tekst` 61T014).
        "datum_tekst": dag_datum_taal(doel.datum),
        "volgende": doel.volgende.isoformat(),
        "volgende_tekst": dag_datum_taal(doel.volgende),
        "vast_tekst": (
            dag_datum_taal(doel.vast.fulfilment_date)
            if doel.vast and doel.vast.fulfilment_date
            else ""
        ),
        "vast_betaald": doel.vast is not None and al_betaald(doel.vast),
        "wijzigen_tot_tekst": (
            f"{dag_datum_taal(timezone.localtime(wijzigen_tot).date())}, "
            f"{timezone.localtime(wijzigen_tot):%H:%M}"
            if wijzigen_tot is not None
            else ""
        ),
        "order": order_kaart(kaart_order, incl_vat=incl_vat) if kaart_order is not None else None,
        "extras": extras,
    }


def stop_preview(schedule: OrderSchedule, *, incl_vat: bool = True) -> dict[str, Any]:
    """De inhoud van de Stoppen-bevestiging. Leest alleen.

    `vervalt`: klaarstaande bestellingen die nog te wijzigen zijn en bij Stoppen
    geannuleerd worden. `gaat_door`: die al vastliggen, met tot wanneer wijzigen
    kon. `laatste_tekst`: de dag van de laatste levering die nog doorgaat, of leeg.
    """
    from recurring_orders.services.levering import wijzigen_tot_voor
    from recurring_orders.services.stop_levering import klaarstaande_bij_stop

    vervalt, gaat_door = klaarstaande_bij_stop(schedule)
    door: list[dict[str, Any]] = []
    for order in gaat_door:
        kaart = order_kaart(order, incl_vat=incl_vat)
        tot = wijzigen_tot_voor(order)
        # Dagen in de taal van de klant (61T015); `datum_zin` staat midden in een zin.
        kaart["wijzigen_tot_tekst"] = (
            f"{dag_datum_taal(timezone.localtime(tot).date())}, {timezone.localtime(tot):%H:%M}"
            if tot is not None
            else ""
        )
        kaart["datum_zin"] = dag_datum_taal(order.fulfilment_date) if order.fulfilment_date else ""
        door.append(kaart)
    laatste = gaat_door[-1].fulfilment_date if gaat_door else None
    return {
        "vervalt": [order_kaart(order, incl_vat=incl_vat) for order in vervalt],
        "gaat_door": door,
        "laatste_tekst": dag_datum_taal(laatste) if laatste is not None else "",
    }


def _geplande_runs(schedule: OrderSchedule, t_m: date, maximaal: int = 8) -> list[date]:
    """De geplande runs vanaf `next_run_date` tot en met `t_m` (nog niet gemaakt)."""
    from recurring_orders.schedule_helpers import first_run_after

    runs: list[date] = []
    dag = schedule.next_run_date
    while dag <= t_m and len(runs) < maximaal:
        runs.append(dag)
        dag = first_run_after(
            frequency=schedule.frequency,
            weekday_mask=list(schedule.weekday_mask or []),
            interval_days=schedule.interval_days,
            from_date=dag,
            until_date=dag,
        )
    return runs


def pauze_preview(schedule: OrderSchedule, t_m: date, *, incl_vat: bool = True) -> dict[str, Any]:
    """Wat Pauzeer t/m `t_m` doet met wat al klaarstaat. Leest alleen.

    Contract: dezelfde links als het annuleren (`create.venster_links`) en dezelfde
    toets (`OrderEditService.can_edit`): `vervalt` wordt geannuleerd, `gaat_door`
    ligt vast. `ook_niet`: geplande runs in de pauze die nog niet gemaakt zijn.
    """
    from recurring_orders.services.create import venster_links
    from recurring_orders.services.levering import klaarstaande_links, mag_vervallen
    from recurring_orders.services.order_link import VERVALLEN_ORDER_STATUSSEN, afhaaldag
    from recurring_orders.services.overgeslagen import overgeslagen_dagen

    vervalt: list[dict[str, Any]] = []
    gaat_door: list[dict[str, Any]] = []
    al_weg = overgeslagen_dagen(schedule)
    for link in venster_links(schedule, t_m):
        order = link.order
        if order.status in VERVALLEN_ORDER_STATUSSEN or afhaaldag(link) < timezone.localdate():
            continue
        doel = vervalt if mag_vervallen(order) else gaat_door
        doel.append(order_kaart(order, incl_vat=incl_vat))
    # Wat al klaarstaat voor ná de pauze gaat gewoon door; dat hoort in de bevestiging en
    # is de eerstvolgende levering (koude blik ronde 3).
    na = [link for link in klaarstaande_links(schedule) if afhaaldag(link) > t_m]
    gaat_door.extend(
        {**order_kaart(link.order, incl_vat=incl_vat), "na_pauze": True} for link in na
    )
    return {
        "vervalt": vervalt,
        "gaat_door": gaat_door,
        # Een al overgeslagen levering hoeft hier niet nog eens (COMMIT_18).
        "ook_niet": [
            dag_datum_taal(dag) for dag in _geplande_runs(schedule, t_m) if dag not in al_weg
        ],
        "eerstvolgende_tekst": dag_datum_taal(afhaaldag(na[0])) if na else "",
        "eerstvolgende": afhaaldag(na[0]) if na else None,
    }
