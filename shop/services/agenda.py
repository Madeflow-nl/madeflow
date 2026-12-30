"""Komende leveringen van een klant, als agenda (PLAN_HERHAALBESTELLING_BEGRIJPELIJK stap 7).

Mijn bestellingen wordt één agenda: losse bestellingen en leveringen uit de vaste bestelling
door elkaar, op datum. Deze module bouwt die lijst; de pagina komt in COMMIT_21. Alleen lezen.

Querytelling hangt niet af van het aantal leveringen: de bestellingen, de vaste bestellingen
(met hun regels en uitzonderingen per prefetch), de producten van uitzonderingen en de
besteltijd van de klant worden elk één keer opgehaald; daarna rekent alles in Python.
"""

from __future__ import annotations

from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Literal

from django.db.models import Prefetch
from django.utils import timezone

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from core.models import Tenant
    from customers.models import Customer
    from orders.models import Order
    from recurring_orders.models import OrderSchedule

Soort = Literal[
    "los", "klaarstaand", "vast", "gepland", "afwijkend", "overgeslagen", "gepauzeerd", "gesloten"
]

#: Zoveel komende leveringen tonen we per vaste bestelling (plan: performance-budget).
PER_AFSPRAAK = 4


@dataclass(frozen=True)
class AgendaRegel:
    naam: str
    aantal: int
    #: Voor de lade (COMMIT_22): wat terug moet naar de levering-API, ongewijzigd.
    product_id: int | None = None
    option_ids: tuple[int, ...] = ()
    custom_text: str = ""


def _optie_ids(opties: Any) -> tuple[int, ...]:
    """Optie-ids uit een opties-snapshot (lijst van dicts met `id`), zoals `regels_snapshot`."""
    return tuple(int(o["id"]) for o in opties or [] if isinstance(o, dict) and "id" in o)


@dataclass(frozen=True)
class AgendaRij:
    """Eén komende levering in de agenda."""

    datum: date
    soort: Soort
    #: De bestelling bij los/klaarstaand/vast; None bij een geplande datum.
    order: Order | None = None
    #: De vaste bestelling waar de levering uit komt; None bij los.
    schedule: OrderSchedule | None = None
    regels: list[AgendaRegel] = field(default_factory=list)
    status_label: str = ""
    wijzigen_tot: datetime | None = None
    te_wijzigen: bool = False
    #: Bij een bestelling uit "eenmalig anders" (COMMIT_22, mockup 8b): de producten die
    #: niet meer pasten (de + gaat uit) en of er een uitzondering op toegepast is.
    vol_ids: tuple[int, ...] = ()
    uit_uitzondering: bool = False
    #: Klaarstaand uit de vaste bestelling: het vaste deel (wat de lade toont en terugstuurt)
    #: en de eenmalige extra's die erin zitten (alleen tonen). Leeg bij andere rijen; dan
    #: gebruikt de lade `regels`. Zonder deze splitsing telde de lade een extra dubbel
    #: (koude blik Fase B ronde 2, bevinding 1).
    vaste_regels: list[AgendaRegel] = field(default_factory=list)
    extra_regels: list[AgendaRegel] = field(default_factory=list)
    #: Bij soort "gesloten": de laatste dichte dag van de sluiting (PLAN_LEVERING_ANDERE_DAG).
    dicht_tot: date | None = None
    #: Bij soort "overgeslagen": de dag van de losse bestelling waar deze levering bij ging
    #: (COMMIT_8). Geen wijzigknop: het staat nu in die bestelling.
    samengevoegd_op: date | None = None


def komende_leveringen(
    customer: Customer,
    tenant: Tenant,
    *,
    per_afspraak: int = PER_AFSPRAAK,
    account: CustomerAccount | None = None,
) -> list[AgendaRij]:
    """Alle komende leveringen van deze klant binnen deze tenant, op datum.

    Contract:
        - Losse komende bestellingen: soort "los". Bestellingen uit een vaste bestelling:
          "klaarstaand" (nog te wijzigen) of "vast".
        - Per lopende vaste bestelling tot `per_afspraak` leveringen (bestellingen die al
          klaarstaan tellen mee), daarna geplande datums: "gepland", "afwijkend" (eenmalig
          anders) of "overgeslagen"; datums binnen een lopende pauze: "gepauzeerd".
        - Een ritmedag op een blokkerende sluiting: één rij "gesloten" per sluiting (met
          `dicht_tot`), de volgende ritmedagen in die sluiting vallen weg. Gaat voor pauze,
          uitzondering en overgeslagen. Sluitingen in één query per aanroep.
        - Een losse bestelling en een levering uit de vaste bestelling op dezelfde dag
          zijn twee rijen. Twee vaste bestellingen: elk hun eigen rijen.
        - Wijzig-deadline: de strengste van bakkerij en klant (`levering.wijzigen_tot`),
          net als `wijzigen_tot_voor`; statuslabel uit `klant_status`.
        - Tenant-veilig: alles via `for_tenant(tenant)` en deze klant.
        - `account`: het klantaccount als de aanroeper het al heeft (scheelt een query);
          None = opzoeken via `account_for_customer` (zonder account geeft dat ook None).
    """
    from accounts.utils import account_for_customer
    from announcements.services import blocking_periods_for
    from pricing.services import get_effective_cutoff

    vandaag = timezone.localdate()
    nu = timezone.now()
    grenzen = [
        get_effective_cutoff(tenant),
        get_effective_cutoff(
            tenant,
            customer.price_category,
            account if account is not None else account_for_customer(customer),
        ),
    ]
    rijen = _bestellingen(customer, tenant, vandaag, nu, grenzen)
    gedekt: dict[int, set[date]] = {}
    klaar: dict[int, int] = {}
    for rij in rijen:
        if rij.schedule is not None and rij.order is not None:
            # Leverdag én ritmedag: een verzette bestelling houdt zijn oude dag bezet.
            dagen = gedekt.setdefault(rij.schedule.pk, set())
            dagen.add(rij.datum)
            dagen.add(rij.order.schedule_link.run_date)
            # Tellen per bestelling, niet per dag: een verzette bezet er twee.
            klaar[rij.schedule.pk] = klaar.get(rij.schedule.pk, 0) + 1
    vaste = _vaste_bestellingen(customer, tenant)
    periodes = blocking_periods_for(tenant, vanaf=vandaag) if vaste else []
    for schedule in vaste:
        al = gedekt.get(schedule.pk, set())
        rest = per_afspraak - klaar.get(schedule.pk, 0)
        rijen += _geplande_rijen(schedule, tenant, al, rest, vandaag, nu, grenzen, periodes)
    return sorted(rijen, key=lambda r: (r.datum, r.schedule is not None, r.order is None))


def _deadline(dag: date | None, grenzen: list[Any]) -> datetime | None:
    from recurring_orders.services.levering import wijzigen_tot

    if dag is None:
        return None
    momenten = [wijzigen_tot(dag, g.cutoff_time, g.order_cutoff_days) for g in grenzen]
    geldig = [m for m in momenten if m is not None]
    return min(geldig) if geldig else None


def _bestellingen(
    customer: Customer, tenant: Tenant, vandaag: date, nu: datetime, grenzen: list[Any]
) -> list[AgendaRij]:
    from orders.models import Order
    from orders.services.order_classification import effective_fulfilment_date
    from recurring_orders.services.order_link import VERVALLEN_ORDER_STATUSSEN

    orders = (
        Order.objects.for_tenant(tenant)
        .filter(customer=customer)
        .exclude(status__in=VERVALLEN_ORDER_STATUSSEN)
        .select_related("schedule_link__schedule")
        .prefetch_related("lines__product", "run_exceptions", "consumed_extra_lines")
    )
    rijen: list[AgendaRij] = []
    for order in orders:
        dag = effective_fulfilment_date(order)
        if dag is None or dag < vandaag or order.status == "completed":
            continue
        rijen.append(_order_rij(order, dag, nu, grenzen))
    return rijen


def _order_rij(order: Order, dag: date, nu: datetime, grenzen: list[Any]) -> AgendaRij:
    """Eén bestaande bestelling als agenda-rij, uit de prefetch (geen query)."""
    from orders.services.order_edit import NON_EDITABLE_STATUSES
    from shop.services.klant_status import klant_statuslabel

    tot = _deadline(dag, grenzen)
    te_wijzigen = (
        order.status not in NON_EDITABLE_STATUSES
        and not order.has_pending_modification
        and not getattr(order, "is_split_parent", False)
        and (tot is None or nu < tot)
    )
    link = getattr(order, "schedule_link", None)
    schedule = link.schedule if link is not None else None
    soort: Soort = "los" if schedule is None else ("klaarstaand" if te_wijzigen else "vast")
    toegepast = next(iter(order.run_exceptions.all()), None)
    lade = soort == "klaarstaand" and order.payment_method != "mollie"
    vast, extra = _vast_en_extra(order) if lade else ([], [])
    return AgendaRij(
        datum=dag,
        soort=soort,
        order=order,
        schedule=schedule,
        regels=[_order_regel(r) for r in order.lines.all()],
        status_label=klant_statuslabel(order, nu, wijzigen_tot=tot),
        wijzigen_tot=tot,
        te_wijzigen=te_wijzigen,
        vol_ids=_vol_ids(toegepast),
        uit_uitzondering=toegepast is not None and not toegepast.behoud,
        vaste_regels=vast,
        extra_regels=extra,
    )


def _vast_en_extra(order: Order) -> tuple[list[AgendaRegel], list[AgendaRegel]]:
    """Het vaste deel van een klaarstaande bestelling en de eenmalige extra's erin.

    Zelfde rekensom als de levering-API (`levering_scope.vaste_deel_snapshot`), zodat wat
    de lade terugstuurt precies het vaste deel is. Uit de prefetch (regels en verbruikte
    extra's): geen query (koude blik ronde 3, bevinding 3).
    """
    from recurring_orders.services.levering_scope import vaste_deel_snapshot

    namen: dict[int, str] = {}
    totaal: dict[int, int] = {}
    for orderregel in order.lines.all():
        product = orderregel.product
        if product is not None and not product.is_shipping_fee:
            namen[product.pk] = product.name
            totaal[product.pk] = totaal.get(product.pk, 0) + int(orderregel.quantity)
    vast = [
        AgendaRegel(
            naam=namen.get(s["product_id"], "product"),
            aantal=int(s["quantity"]),
            product_id=int(s["product_id"]),
            option_ids=tuple(s["option_ids"]),
            custom_text=s["custom_text"] or "",
        )
        for s in vaste_deel_snapshot(list(order.lines.all()), _extra_per_product(order))
        if s["product_id"] in totaal
    ]
    per_product: dict[int, int] = {}
    for vaste in vast:
        pid = int(vaste.product_id or 0)
        per_product[pid] = per_product.get(pid, 0) + vaste.aantal
    extra = [
        AgendaRegel(naam=namen[pid], aantal=aantal - per_product.get(pid, 0))
        for pid, aantal in totaal.items()
        if aantal > per_product.get(pid, 0)
    ]
    return [r for r in vast if r.aantal > 0], extra


def _order_regel(regel: Any) -> AgendaRegel:
    """Een orderregel; verzendkosten en losse tekstregels gaan niet terug naar de lade."""
    product = regel.product
    return AgendaRegel(
        naam=product.name if product else regel.description,
        aantal=int(regel.quantity),
        product_id=(
            regel.product_id if product is not None and not product.is_shipping_fee else None
        ),
        option_ids=_optie_ids(regel.selected_options),
        custom_text=regel.custom_text or "",
    )


def _extra_per_product(order: Order) -> dict[int, int]:
    """De eenmalige extra's die in deze bestelling zitten, per product (uit de prefetch)."""
    per: dict[int, int] = {}
    for extra in order.consumed_extra_lines.all():
        per[extra.product_id] = per.get(extra.product_id, 0) + int(extra.quantity)
    return per


def _vol_ids(uitzondering: Any) -> tuple[int, ...]:
    """De producten die bij het genereren niet (helemaal) meer pasten."""
    if uitzondering is None:
        return ()
    return tuple(
        int(n["product_id"])
        for n in uitzondering.niet_ingepland
        if n.get("ingepland", 0) < n.get("gevraagd", 0)
    )


def _vaste_bestellingen(customer: Customer, tenant: Tenant) -> list[OrderSchedule]:
    from recurring_orders.models import (
        OrderSchedule,
        ScheduleOrderLink,
        ScheduleRunException,
        ScheduleTemplateLine,
    )

    return list(
        OrderSchedule.objects.for_tenant(tenant)
        .filter(customer=customer, is_active=True)
        .select_related("template", "template__pickup_location")
        .prefetch_related(
            Prefetch(
                "template__lines",
                queryset=ScheduleTemplateLine.objects.select_related("product").order_by("id"),
            ),
            # Met de losse bestelling waar een levering bij ging (COMMIT_8), zonder extra query.
            Prefetch(
                "run_exceptions",
                queryset=ScheduleRunException.objects.for_tenant(tenant).select_related(
                    "samengevoegd_met"
                ),
            ),
            # Komende links: een geannuleerde (overgeslagen) bestelling hoort als
            # "overgeslagen" in de agenda, niet als geplande levering.
            Prefetch(
                "links",
                queryset=ScheduleOrderLink.objects.filter(
                    run_date__gte=timezone.localdate()
                ).select_related("order"),
            ),
        )
        .order_by("next_run_date", "pk")
    )


def _geplande_rijen(
    schedule: OrderSchedule,
    tenant: Tenant,
    gedekt: set[date],
    aantal: int,
    vandaag: date,
    nu: datetime,
    grenzen: list[Any],
    periodes: list[Any],
) -> list[AgendaRij]:
    """De komende geplande datums van één vaste bestelling, zonder query per datum.

    Sluitingen tellen vanaf de eerste ritmedag na vandaag, niet vanaf `next_run_date`: de cron
    schuift die al vóór de sluiting voorbij (`closure_shift`), en juist dan moet de klant zien
    waarom er een gat zit (koude blik COMMIT_1). Over een sluiting springt de lus in één keer.
    """
    from announcements.services import einde_dicht

    if schedule.template is None or aantal <= 0:
        return []
    locatie = schedule.template.pickup_location_id
    samen = _samengevoegd(schedule, vandaag)
    uitzonderingen = _open_uitzonderingen(schedule, samen)
    vervallen, door_sluiting = _vervallen_dagen(schedule, periodes, locatie, zonder=set(samen))
    namen = _productnamen(tenant, uitzonderingen.values())
    pauze, begin = _pauze_en_begin(schedule, vandaag)

    vooraf = _vooraf_overgeslagen(vervallen, uitzonderingen, periodes, locatie)
    rijen = _samengevoegde_rijen(schedule, samen, gedekt)[:aantal]
    rijen += _eerder_overgeslagen(schedule, vooraf, gedekt, vandaag, begin)[: aantal - len(rijen)]
    # Door een sluiting vervallen bestellingen: dicht op hun afhaaldag, niet "overgeslagen".
    rijen += [
        _gesloten_rij(schedule, dag, tot, te_verzetten=False)
        for dag, (_, tot) in sorted(door_sluiting.items())
        if dag > vandaag and dag not in gedekt
    ][: aantal - len(rijen)]
    bezet = (
        gedekt
        | set(samen)
        | {r.datum for r in rijen}
        | {d for dag, (ritme, _) in door_sluiting.items() for d in (dag, ritme)}
    )
    dicht, dag = _dicht_voor_begin(schedule, periodes, bezet, begin, vandaag)
    rijen += dicht[: aantal - len(rijen)]
    for _ in range(aantal * 6 + 10):
        if len(rijen) >= aantal:
            break
        dicht_tot = einde_dicht(periodes, locatie, dag) if dag > vandaag else None
        if dicht_tot is None:
            if dag > vandaag and dag not in bezet:
                uitz = uitzonderingen.get(dag)
                rijen.append(
                    _rij(schedule, dag, uitz, pauze, namen, nu, grenzen, vervallen=dag in vervallen)
                )
        elif dag not in bezet:
            # Eén rij per sluiting; de ritmedagen erin tellen niet en kosten geen stap.
            volgende = _na_sluiting(schedule, dag, dicht_tot)
            if volgende is None:
                break  # Kapot ritme of eindeloze sluiting: liever minder rijen dan een crash.
            rijen.append(_gesloten_rij(schedule, dag, dicht_tot))
            dag = volgende
            continue
        # Een bezette (verzette) dichte dag: één stap verder en daar opnieuw toetsen.
        dag = _volgende_ritmedag(schedule, dag)
    return rijen


def _vooraf_overgeslagen(
    vervallen: set[date], uitzonderingen: dict[date, Any], periodes: list[Any], locatie: int | None
) -> set[date]:
    """Overgeslagen dagen die de generator al passeerde (vóór de volgende levering).

    Een dag die door een sluiting verviel is niet door de klant overgeslagen: gesloten gaat voor.
    """
    from announcements.services import einde_dicht
    from recurring_orders.models import SOORT_OVERSLAAN

    overgeslagen = {d for d, u in uitzonderingen.items() if u.soort == SOORT_OVERSLAAN}
    return {d for d in vervallen | overgeslagen if einde_dicht(periodes, locatie, d) is None}


def _dicht_voor_begin(
    schedule: OrderSchedule, periodes: list[Any], bezet: set[date], begin: date, vandaag: date
) -> tuple[list[AgendaRij], date]:
    """Gesloten rijen tussen vandaag en `next_run_date`, plus de dag waar de gewone lus verdergaat.

    Loopt een sluiting door over `begin`, dan gaat de lus pas ná die sluiting verder: één rij
    per sluiting (koude blik ronde 4).

    Alleen als er in dat venster een sluiting voor dit afhaalpunt valt; anders geen enkele stap,
    zodat een reeks die ver vooruit begint het rijenbudget niet opmaakt (koude blik ronde 3).
    Een dichte dag telt alleen als de reeks toen al liep en het ritme vanaf die dag precies op
    `begin` uitkomt (`closure_shift`); een latere start geeft zo geen verzonnen dichte dagen.
    Grens: na een weekdagwissel telt een dichte dag op de nieuwe weekdag ook, want de
    geschiedenis van het ritme is niet opgeslagen; de bakkerij is die dag dan wel echt dicht.
    """
    from announcements.services import einde_dicht
    from recurring_orders.services.levering_datum import komt_uit_op

    locatie = schedule.template.pickup_location_id if schedule.template else None
    if begin <= vandaag or not any(
        p.geldt_voor(locatie) and p.start < begin and p.end > vandaag for p in periodes
    ):
        return [], begin
    rijen: list[AgendaRij] = []
    hervat = begin
    dag = max(_eerste_ritmedag(schedule, begin, vandaag), schedule.start_date)
    for _ in range(400):
        if dag >= begin:
            break
        dicht_tot = einde_dicht(periodes, locatie, dag)
        if dicht_tot is not None and dag not in bezet and komt_uit_op(schedule, dag, begin):
            rijen.append(_gesloten_rij(schedule, dag, dicht_tot))
            volgende = _na_sluiting(schedule, dag, dicht_tot)
            if volgende is None:
                break
            hervat = max(hervat, volgende)
            dag = volgende
            continue
        dag = _volgende_ritmedag(schedule, dag)
    return rijen, hervat


def _volgende_ritmedag(schedule: OrderSchedule, dag: date) -> date:
    from recurring_orders.schedule_helpers import calculate_next_run_date

    return calculate_next_run_date(
        frequency=schedule.frequency,
        weekday_mask=list(schedule.weekday_mask or []),
        interval_days=schedule.interval_days,
        from_date=dag,
    )


def _na_sluiting(schedule: OrderSchedule, dag: date, dicht_tot: date) -> date | None:
    """Eerste ritmedag na de sluiting, of None als het ritme daar niet komt."""
    from recurring_orders.schedule_helpers import first_run_after

    try:
        return first_run_after(
            frequency=schedule.frequency,
            weekday_mask=list(schedule.weekday_mask or []),
            interval_days=schedule.interval_days,
            from_date=dag,
            until_date=dicht_tot,
        )
    except ValueError:
        return None


def _eerste_ritmedag(schedule: OrderSchedule, begin: date, vandaag: date) -> date:
    """Eerste ritmedag na vandaag, nooit later dan `begin` (de dag waar de reeks nu staat)."""
    from recurring_orders.models import FREQUENCY_SPECIFIC_WEEKDAYS
    from recurring_orders.schedule_helpers import calculate_next_run_date
    from recurring_orders.services.ritme_start import _vroegste_ankerdag

    if begin <= vandaag:
        return begin
    if schedule.frequency == FREQUENCY_SPECIFIC_WEEKDAYS:
        # Terugtellen kent geen weekdagmasker; vooruit vanaf vandaag wel.
        eerste = calculate_next_run_date(
            frequency=schedule.frequency,
            weekday_mask=list(schedule.weekday_mask or []),
            interval_days=schedule.interval_days,
            from_date=vandaag,
        )
        return min(eerste, begin)
    return _vroegste_ankerdag(schedule, begin, vandaag)


def _gesloten_rij(
    schedule: OrderSchedule, dag: date, dicht_tot: date, *, te_verzetten: bool = True
) -> AgendaRij:
    """`te_wijzigen` betekent hier: deze levering kan nog naar een andere dag. Niet als de
    bestelling van die dag al door de sluiting verviel (de service weigert dat)."""
    from shop.services.klant_status import GESLOTEN

    return AgendaRij(
        datum=dag,
        soort="gesloten",
        schedule=schedule,
        status_label=GESLOTEN,
        dicht_tot=dicht_tot,
        te_wijzigen=te_verzetten,
    )


def _samengevoegd(schedule: OrderSchedule, vandaag: date) -> dict[date, date]:
    """{ritmedag: dag van de losse bestelling} voor komende leveringen die erbij gingen.

    Vervalt de losse bestelling, dan is de ritmedag gewoon overgeslagen.
    """
    from recurring_orders.services.order_link import VERVALLEN_ORDER_STATUSSEN

    return {
        u.run_date: u.samengevoegd_met.pickup_date
        for u in schedule.run_exceptions.all()
        if u.run_date > vandaag
        and u.samengevoegd_met is not None
        and u.samengevoegd_met.pickup_date is not None
        and u.samengevoegd_met.status not in VERVALLEN_ORDER_STATUSSEN
    }


def _open_uitzonderingen(schedule: OrderSchedule, samen: dict[date, date]) -> dict[date, Any]:
    """Uitzonderingen die de generator nog niet toepaste en die niet samengevoegd zijn."""
    return {
        u.run_date: u
        for u in schedule.run_exceptions.all()
        if u.toegepast_op_order_id is None and u.run_date not in samen
    }


def _samengevoegde_rijen(
    schedule: OrderSchedule, samen: dict[date, date], gedekt: set[date]
) -> list[AgendaRij]:
    return [
        _samengevoegd_rij(schedule, dag, op)
        for dag, op in sorted(samen.items())
        if dag not in gedekt
    ]


def _samengevoegd_rij(schedule: OrderSchedule, dag: date, op: date) -> AgendaRij:
    from shop.services.klant_status import SAMENGEVOEGD

    return AgendaRij(
        datum=dag,
        soort="overgeslagen",
        schedule=schedule,
        status_label=SAMENGEVOEGD,
        samengevoegd_op=op,
    )


def _vervallen_dagen(
    schedule: OrderSchedule,
    periodes: list[Any],
    locatie: int | None,
    *,
    zonder: AbstractSet[date] = frozenset(),
) -> tuple[set[date], dict[date, tuple[date, date]]]:
    """Geannuleerde bestellingen uit de prefetch, per bestelling op sluiting getoetst.

    Terug: (ritme- en leverdagen van bestellingen die de klant oversloeg, {afhaaldag: (ritmedag,
    einde sluiting)} van bestellingen die vervielen omdat hun afhaaldag dicht ging). Per
    bestelling, want een verzette bestelling heeft twee dagen en alleen de afhaaldag kan dicht
    zijn (koude blik ronde 5).
    """
    from announcements.services import einde_dicht
    from recurring_orders.services.order_link import VERVALLEN_ORDER_STATUSSEN, afhaaldag

    overgeslagen: set[date] = set()
    door_sluiting: dict[date, tuple[date, date]] = {}
    for link in schedule.links.all():
        # Een samengevoegde levering (COMMIT_8) heeft haar eigen rij; geen "overgeslagen".
        if link.order.status not in VERVALLEN_ORDER_STATUSSEN or link.run_date in zonder:
            continue
        dag = afhaaldag(link)
        tot = einde_dicht(periodes, locatie, dag)
        if tot is not None:
            door_sluiting[dag] = (link.run_date, tot)
        else:
            overgeslagen |= {link.run_date, dag}
    return overgeslagen, door_sluiting


def _pauze_en_begin(schedule: OrderSchedule, vandaag: date) -> tuple[date | None, date]:
    """De lopende pauze (of None) en de eerste ritmedag om te tonen.

    In een pauze tellen we terug naar de eerste ritmedag na vandaag, zodat de dagen
    in de pauze als "gepauzeerd" in de agenda staan.
    """
    from recurring_orders.services.ritme_start import _vroegste_ankerdag

    pauze = schedule.paused_until
    if pauze is None or pauze < vandaag:
        return None, schedule.next_run_date
    return pauze, _vroegste_ankerdag(schedule, schedule.next_run_date, vandaag)


def _eerder_overgeslagen(
    schedule: OrderSchedule, vervallen: set[date], gedekt: set[date], vandaag: date, begin: date
) -> list[AgendaRij]:
    """Overgeslagen bestellingen vóór het begin van de reeks (bijv. "alleen deze: overslaan").

    Anders lijkt die dag gewoon leeg in de agenda.
    """
    from shop.services.klant_status import OVERGESLAGEN

    return [
        AgendaRij(datum=d, soort="overgeslagen", schedule=schedule, status_label=OVERGESLAGEN)
        for d in sorted(d for d in vervallen if vandaag < d < begin and d not in gedekt)
    ]


def _rij(
    schedule: OrderSchedule,
    dag: date,
    uitzondering: Any,
    pauze: date | None,
    namen: dict[int, str],
    nu: datetime,
    grenzen: list[Any],
    *,
    vervallen: bool = False,
) -> AgendaRij:
    from recurring_orders.models import SOORT_OVERSLAAN
    from recurring_orders.services.regels_voor import vaste_regels_voor
    from shop.services.klant_status import ALLEEN_DEZE_KEER, GEPAUZEERD, GEPLAND, OVERGESLAGEN

    assert schedule.template is not None
    tot = _deadline(dag, grenzen)
    te_wijzigen = tot is None or nu < tot
    if pauze is not None and dag <= pauze:
        return AgendaRij(datum=dag, soort="gepauzeerd", schedule=schedule, status_label=GEPAUZEERD)
    if vervallen or (uitzondering is not None and uitzondering.soort == SOORT_OVERSLAAN):
        return AgendaRij(
            datum=dag,
            soort="overgeslagen",
            schedule=schedule,
            status_label=OVERGESLAGEN,
            wijzigen_tot=tot,
            te_wijzigen=te_wijzigen,
        )
    if uitzondering is not None:
        # Een vastgezette dag (`behoud`) is gewoon gepland, alleen met de oude regels.
        soort: Soort = "gepland" if uitzondering.behoud else "afwijkend"
        regels = [
            AgendaRegel(
                naam=namen.get(r["product_id"], "product"),
                aantal=int(r["quantity"]),
                product_id=int(r["product_id"]),
                option_ids=_optie_ids(r.get("selected_options")),
                custom_text=r.get("custom_text") or "",
            )
            for r in uitzondering.regels
        ]
        return AgendaRij(
            datum=dag,
            soort=soort,
            schedule=schedule,
            regels=regels,
            status_label=GEPLAND if uitzondering.behoud else ALLEEN_DEZE_KEER,
            wijzigen_tot=tot,
            te_wijzigen=te_wijzigen,
        )
    vast = vaste_regels_voor(schedule.template.lines.all(), dag).regels
    return AgendaRij(
        datum=dag,
        soort="gepland",
        schedule=schedule,
        regels=[
            AgendaRegel(
                naam=r.product.name,
                aantal=int(r.quantity),
                product_id=r.product_id,
                option_ids=_optie_ids(r.selected_options),
                custom_text=r.custom_text or "",
            )
            for r in vast
        ],
        status_label=GEPLAND,
        wijzigen_tot=tot,
        te_wijzigen=te_wijzigen,
    )


def _productnamen(tenant: Tenant, uitzonderingen: Any) -> dict[int, str]:
    from products.models import Product

    ids = {r["product_id"] for u in uitzonderingen for r in u.regels}
    if not ids:
        return {}
    return dict(Product.objects.for_tenant(tenant).filter(pk__in=ids).values_list("pk", "name"))
