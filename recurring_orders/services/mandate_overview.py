"""Wat de klant bevestigt: de regels, het ritme en het bedrag per keer.

Eén bron voor twee gezichten: de bevestigmail (COMMIT_4) en de publieke
bevestigpagina (COMMIT_6) tonen exact hetzelfde bedrag. Twee keer uitrekenen zou
betekenen dat de klant iets anders bevestigt dan hij leest.

De prijs wordt niet uit een snapshot gelezen maar live geresolved, langs
precies dezelfde weg als de order-creatie: basisprijs per prijscategorie van de
klant, plus de gekozen opties, plus een eventuele tekst-toeslag, en voor
particulieren omgerekend naar inclusief btw per stuk vóór het maal het aantal
gaat (``orders/services/order_create.py::_calculate_line_prices``).

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import override as translation_override

from accounts.utils import account_for_customer
from pricing.services import resolve_price_for_account
from pricing.utils import price_excl_to_incl

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from core.models import Tenant
    from customers.models import Customer
    from orders.models import Order, PickupLocation
    from orders.models.order_line import OrderLine
    from payments.models import DirectDebitMandate
    from products.models import PriceCategory, Product
    from recurring_orders.models import OrderSchedule
    from recurring_orders.models.extra import ScheduleExtraLine
    from recurring_orders.models.template import ScheduleTemplate, ScheduleTemplateLine

    #: Een regel die de klant leest: uit een herhaal-template, uit een bestelling,
    #: of een eenmalige extra. Alle drie dragen ze product, aantal, opties en tekst
    #: (de extra kent opties noch tekst en levert daar lege waarden voor).
    LeesbareRegel = ScheduleTemplateLine | OrderLine | ScheduleExtraLine

_WEEKDAGEN = [
    "maandag",
    "dinsdag",
    "woensdag",
    "donderdag",
    "vrijdag",
    "zaterdag",
    "zondag",
]

_FREQUENCY_LABELS = {
    "weekly": "Wekelijks",
    "biweekly": "Tweewekelijks",
    "monthly": "Maandelijks",
    "specific_weekdays": "Op specifieke weekdagen",
    "custom_interval": "Op vast interval",
}

#: Hoe het bedrag heet in de mail en op de pagina, per frequentie.
_PERIOD_LABELS = {
    "weekly": "Per week",
    "biweekly": "Per keer",
    "monthly": "Per maand",
    "specific_weekdays": "Per keer",
    "custom_interval": "Per keer",
}


@dataclass(frozen=True)
class MandateLine:
    """Eén regel zoals de klant hem leest."""

    quantity: int
    product_name: str
    amount: Decimal | None
    #: Het product achter de regel (voor een foto in de mail); None bij een verzendregel.
    product: Any = None
    #: Namen van de gekozen opties ("Gesneden"), voor de backoffice-preview.
    opties: tuple[str, ...] = ()


@dataclass(frozen=True)
class MandateOverview:
    """Alles wat de klant nodig heeft om te snappen wat hij bevestigt."""

    lines: list[MandateLine]
    total: Decimal
    period_label: str
    ritme_label: str
    pickup_location_name: str
    incl_vat: bool
    # De neutrale broer van `pickup_location_name`: bij afhalen staat hier het
    # afhaalpunt, bij bezorgen de plaats. `pickup_location_name` blijft bestaan
    # zolang de mails hem lezen (die volgen in een eigen commit) en is bij een
    # bezorgafspraak leeg.
    fulfilment_type: str = "pickup"
    locatie_label: str = "Afhaalpunt"
    locatie_waarde: str = ""
    # Bron van `ritme_label` en `period_label`, zodat een mail ze in zijn eigen taal kan
    # tonen (78T005); het NL-label hierboven blijft de waarheid voor pagina en bewijs.
    frequency: str = ""
    weekdagen: tuple[int, ...] = ()
    # Het ritme midden in een zin in de taal van het scherm; alleen gevuld door `bakker_overzicht`.
    ritme_zin: str = ""


def _ritme_weekdagen(schedule: OrderSchedule) -> tuple[int, ...]:
    """De weekdagen achter "Elke ..." in `_ritme_label`; leeg bij een frequentie-label."""
    if schedule.frequency == "weekly" and schedule.next_run_date:
        return (schedule.next_run_date.weekday(),)
    if schedule.frequency == "specific_weekdays" and schedule.weekday_mask:
        return tuple(d for d in sorted(schedule.weekday_mask) if 0 <= d <= 6)
    return ()


def _ritme_label(schedule: OrderSchedule) -> str:
    """ "Elke vrijdag" waar dat kan, anders het nette frequentie-label.

    De weekdag komt van de eerstvolgende afhaaldatum: dat is de dag die de klant
    op zijn kaart ziet staan.
    """
    if schedule.frequency == "weekly" and schedule.next_run_date:
        return f"Elke {_WEEKDAGEN[schedule.next_run_date.weekday()]}"
    if schedule.frequency == "specific_weekdays" and schedule.weekday_mask:
        dagen = [_WEEKDAGEN[d] for d in sorted(schedule.weekday_mask) if 0 <= d <= 6]
        if len(dagen) == 1:
            return f"Elke {dagen[0]}"
        if dagen:
            return f"Elke {', '.join(dagen[:-1])} en {dagen[-1]}"
    return _FREQUENCY_LABELS.get(schedule.frequency, schedule.frequency)


def _ritme_label_voor_dag(frequency: str, dag: date | None) -> str:
    """ "Elke zaterdag" bij een wekelijkse herhaling op een bekende afhaaldag.

    Zonder afhaaldag, of bij een ander ritme, het nette frequentie-label. Dit
    is de order-kant van ``_ritme_label``, die op een herhaling de
    eerstvolgende run-datum gebruikt.
    """
    if frequency == "weekly" and dag is not None:
        return f"Elke {_WEEKDAGEN[dag.weekday()]}"
    return _FREQUENCY_LABELS.get(frequency, frequency)


def _leeg_overzicht() -> MandateOverview:
    """Niets te tonen: geen herhaling, of een herhaling zonder template."""
    return MandateOverview(
        lines=[],
        total=Decimal("0.00"),
        period_label="Per keer",
        ritme_label="",
        pickup_location_name="",
        incl_vat=False,
    )


def build_mandate_overview(mandate: DirectDebitMandate) -> MandateOverview:
    """Wat er per keer klaarstaat en wat dat kost, voor een machtiging.

    Dunne schil om ``build_schedule_overview``: een machtiging draagt geen
    eigen prijzen, alleen de herhaling en de klant waarvoor gerekend wordt.
    """
    schedule = mandate.schedule
    if schedule is None:
        return _leeg_overzicht()
    return build_schedule_overview(schedule, mandate.customer)


def build_schedule_overview(
    schedule: OrderSchedule, customer: Customer, *, op_dag: date | None = None
) -> MandateOverview:
    """Reken uit wat er per keer klaarstaat en wat dat kost.

    Waarheids-contract: het bedrag is wat de klant bij de eerstvolgende
    bestelling betaalt, langs hetzelfde prijs-pad als de order-creatie. Een
    regel zonder prijs (product uit de categorie gehaald) krijgt ``None`` en
    telt niet mee in het totaal; de mail en de pagina tonen daar "Prijs op
    aanvraag". Muteert niets.

    ``customer`` bepaalt de prijscategorie en dus de bedragen: geef altijd de
    klant van deze herhaling mee, nooit de ingelogde bezoeker.

    Losgemaakt van het mandaat op 1 sep 2026, zodat het pad zonder incasso
    hetzelfde live bedrag kan tonen. De rekensom is niet veranderd.

    ``op_dag``: de regels die op die dag gelden (weekdag-set als die er is), voor een
    mail over één weekdag; zonder: de vaste bestelling als geheel (gedeelde regels).
    """
    if schedule.template is None:
        return _leeg_overzicht()
    template = schedule.template
    from recurring_orders.services.regels_voor import alleen_gedeeld, vaste_regels_voor

    return _overzicht(
        # De vaste bestelling als geheel: gedeelde regels, geen weekdag-sets; of de
        # regels van één dag.
        regels=(
            vaste_regels_voor(template.lines.all(), op_dag).regels
            if op_dag is not None
            else alleen_gedeeld(template.lines.all())
        ),
        customer=customer,
        frequency=schedule.frequency,
        ritme_label=_ritme_label(schedule),
        weekdagen=_ritme_weekdagen(schedule),
        pickup_location=template.pickup_location,
        fulfilment_type=template.fulfilment_type,
        locatie_waarde=_bezorgplaats_voor_sjabloon(template, customer),
        tenant=schedule.tenant,
    )


def build_order_overview(
    order: Order,
    customer: Customer,
    *,
    frequency: str = "weekly",
) -> MandateOverview:
    """Wat er zou terugkomen als deze bestelling zich herhaalde, en wat dat kost.

    Waarheids-contract: dezelfde rekensom als ``build_schedule_overview``, maar
    op een bestelling waar nog geen afspraak aan hangt. Dat is de enige stand
    van zaken op de plekken waar de klant het aanzet: in de modal in Mijn
    bestellingen, in de checkout en op de bevestigingspagina bestaat de
    herhaling nog niet. Muteert niets.

    ``frequency`` is wat de klant kiest; hij bepaalt alleen de labels, niet het
    bedrag. Het ritme heet naar de afhaaldag van deze bestelling ("Elke
    zaterdag"), want dat is de dag die terugkomt.
    """
    return _overzicht(
        regels=order.lines.all(),
        customer=customer,
        frequency=frequency,
        ritme_label=_ritme_label_voor_dag(frequency, order.fulfilment_date),
        weekdagen=(
            (order.fulfilment_date.weekday(),)
            if frequency == "weekly" and order.fulfilment_date is not None
            else ()
        ),
        pickup_location=order.pickup_location,
        fulfilment_type=order.fulfilment_type,
        locatie_waarde=order.location_display,
        tenant=order.tenant,
    )


def _bezorgplaats_voor_sjabloon(template: ScheduleTemplate, customer: Customer) -> str:
    """De leesbare bezorgplek van een sjabloon, in dezelfde vorm als `location_display`.

    De plaats uit de adres-snapshot als die er is, anders die van de klantkaart,
    anders het woord "Bezorging". Dat is precies wat `Order.location_display`
    voor een bezorgorder teruggeeft; hier staat geen tweede weergaveregel, alleen
    dezelfde regel voor een sjabloon dat nog geen order is.
    """
    from customers.models import Address

    plaats = (template.shipping_city or "").strip()
    if plaats:
        return plaats
    addr = (
        Address.objects.filter(customer=customer, kind=Address.KIND_SHIPPING).order_by("id").first()
    )
    plaats = (addr.city or "").strip() if addr else ""
    return plaats or "Bezorging"


def _verzendkosten_regel(
    tenant: Tenant,
    customer: Customer,
    category: PriceCategory,
    account: CustomerAccount | None,
    *,
    subtotaal_incl: Decimal,
    incl_vat: bool,
) -> MandateLine | None:
    """De verzendregel die de generator straks óók op de bestelling zet, of None.

    Waarheids-contract: hetzelfde antwoord als `create_order` geeft. Die haalt
    het verzendkostenproduct op (`is_shipping_fee`, actief) en laat de regel weg
    zodra het subtotaal inclusief btw boven de gratis-verzenddrempel uitkomt
    (`get_effective_thresholds`). Zonder deze regel zou de klant vóór akkoord een
    lager bedrag lezen dan hij op de factuur ziet, en dat is precies de belofte
    die dit blok moet waarmaken.

    Geen verzendkostenproduct betekent None: de poort laat een bezorgafspraak dan
    sowieso niet ontstaan (`services/self_start.py`), en stilletjes nul rekenen
    zou hier de verkeerde belofte zijn.
    """
    from products.services.verzendproduct import verzendproduct_voor

    # Dezelfde keuze als `_get_shipping_product`: verzendproduct_voor(tenant,
    # "bezorgen"). Anders toont dit blok de prijs van het ene product terwijl de
    # factuur die van het andere rekent.
    product = verzendproduct_voor(tenant, "bezorgen")
    if product is None or product.vat_category_id is None:
        return None

    from pricing.services import get_effective_thresholds

    thresholds = get_effective_thresholds(tenant=tenant, price_category=category, account=account)
    if (
        thresholds.free_shipping_threshold is not None
        and subtotaal_incl >= thresholds.free_shipping_threshold
    ):
        return None

    return MandateLine(
        quantity=1,
        product_name=product.name,
        amount=_verzendbedrag(product, category, account, incl_vat=incl_vat),
    )


def _toeslag_regel(
    account: CustomerAccount | None, regels: Iterable[LeesbareRegel], *, incl_vat: bool
) -> MandateLine | None:
    """De toeslag kleine bestelling die de generator straks ook op de bestelling zet.

    Waarheids-contract: dezelfde regel als ``voeg_toeslag_toe`` in ``create_order``
    (stuks zonder verzendregels, precies op de grens geen toeslag, nooit korting).
    """
    from orders.services.kleine_bestelling import toeslag_regel_schatting

    stuks = sum(
        regel.quantity
        for regel in regels
        if regel.product is not None and not regel.product.is_shipping_fee
    )
    schatting = toeslag_regel_schatting(account, stuks, incl_vat=incl_vat)
    if schatting is None:
        return None
    naam, bedrag = schatting
    return MandateLine(quantity=1, product_name=naam, amount=bedrag)


def _verzendbedrag(
    product: Product,
    category: PriceCategory,
    account: CustomerAccount | None,
    *,
    incl_vat: bool,
) -> Decimal | None:
    """Wat de verzendregel op de factuur gaat kosten, of None als er geen prijs is.

    Gaat bewust langs `_get_product_price` van de order-creatie zelf en niet
    langs `resolve_price_for_account`. Een verzendproduct wordt namelijk anders
    geprijsd dan een broodje: geen categorie-afleiding, wel terugval op de
    default-categorie, en de klantkorting alleen als
    `account.discount_includes_shipping` aan staat. Rekende dit blok het op de
    gewone manier, dan las een horecaklant met korting een lager bedrag dan zijn
    factuur, en dat is precies de belofte die dit blok moet waarmaken.
    """
    from django.core.exceptions import ValidationError

    from orders.services.order_create import _get_product_price

    try:
        excl = _get_product_price(product, category, account)
    except ValidationError:
        return None
    if not incl_vat:
        return excl.quantize(Decimal("0.01"))
    vat_rate = product.vat_category.rate if product.vat_category else Decimal("0")
    return price_excl_to_incl(excl, vat_rate)


def _overzicht(
    *,
    regels: Iterable[LeesbareRegel],
    customer: Customer,
    frequency: str,
    ritme_label: str,
    pickup_location: PickupLocation | None,
    weekdagen: tuple[int, ...] = (),
    fulfilment_type: str = "pickup",
    locatie_waarde: str = "",
    tenant: Tenant | None = None,
) -> MandateOverview:
    """De gedeelde rekenkern achter beide ingangen.

    Eén pad, zodat een herhaling en de bestelling waar hij uit ontstaat nooit
    een ander bedrag kunnen tonen. ``regels`` mag een ``ScheduleTemplateLine``-
    of een ``OrderLine``-verzameling zijn: ``_line_amount`` leest van allebei
    dezelfde vier velden (product, aantal, opties, tekst).

    Twee soorten regels vallen eruit, en allebei alleen op het order-pad: een
    vrije regel zonder product (die kan geen prijs hebben) en een verzendregel
    (die hoort bij het bezorgen van deze ene bestelling, niet bij wat er
    terugkomt). Een template-regel heeft altijd een product, dus voor een
    herhaling verandert er niets.
    """
    category = customer.price_category
    account = account_for_customer(customer)
    incl_vat = bool(category.display_incl_vat)

    lines: list[MandateLine] = []
    total = Decimal("0.00")
    for line in regels:
        if line.product is None or line.product.is_shipping_fee:
            continue
        amount = _line_amount(line, category, account, incl_vat=incl_vat)
        lines.append(
            MandateLine(
                quantity=line.quantity,
                product_name=line.product.name,
                amount=amount,
                product=line.product,
                opties=tuple(opt.get("name", "") for opt in (line.selected_options or [])),
            )
        )
        if amount is not None:
            total += amount

    if fulfilment_type == "delivery" and tenant is not None:
        subtotaal_incl = total if incl_vat else _subtotaal_incl(regels, category, account)
        verzendregel = _verzendkosten_regel(
            tenant,
            customer,
            category,
            account,
            subtotaal_incl=subtotaal_incl,
            incl_vat=incl_vat,
        )
        if verzendregel is not None:
            lines.append(verzendregel)
            if verzendregel.amount is not None:
                total += verzendregel.amount
        toeslagregel = _toeslag_regel(account, regels, incl_vat=incl_vat)
        if toeslagregel is not None and toeslagregel.amount is not None:
            lines.append(toeslagregel)
            total += toeslagregel.amount

    return MandateOverview(
        lines=lines,
        total=total,
        period_label=_PERIOD_LABELS.get(frequency, "Per keer"),
        ritme_label=ritme_label,
        pickup_location_name=pickup_location.name if pickup_location else "",
        incl_vat=incl_vat,
        fulfilment_type=fulfilment_type,
        locatie_label="Bezorgadres" if fulfilment_type == "delivery" else "Afhaalpunt",
        locatie_waarde=(
            locatie_waarde
            if fulfilment_type == "delivery"
            else (pickup_location.name if pickup_location else "")
        ),
        frequency=frequency,
        weekdagen=weekdagen,
    )


def _subtotaal_incl(
    regels: Iterable[LeesbareRegel],
    category: PriceCategory,
    account: CustomerAccount | None,
) -> Decimal:
    """Het subtotaal inclusief btw, alleen voor de gratis-verzenddrempel.

    `create_order` toetst die drempel op het bedrag inclusief btw, ongeacht hoe
    de klant zijn prijzen ziet. Een zakelijke klant die exclusief btw kijkt zou
    anders net onder de drempel uitkomen waar de factuur er net boven zit.
    """
    totaal = Decimal("0.00")
    for line in regels:
        if line.product is None or line.product.is_shipping_fee:
            continue
        bedrag = _line_amount(line, category, account, incl_vat=True)
        if bedrag is not None:
            totaal += bedrag
    return totaal


@dataclass(frozen=True)
class KlantPrijscontext:
    """Wat de prijs van een regel bepaalt buiten de regel zelf: categorie en korting."""

    category: PriceCategory
    account: CustomerAccount | None
    incl_vat: bool


def prijscontext_voor(customer: Customer) -> KlantPrijscontext:
    """Haal de prijsbepalende klantgegevens één keer op.

    Waarheids-contract: dezelfde categorie en korting die ``_overzicht`` gebruikt.
    Bedoeld om hergebruikt te worden over meerdere regels van dezelfde klant, zodat
    een lijst met kaarten niet per regel opnieuw de klantgegevens ophaalt.
    """
    category = customer.price_category
    return KlantPrijscontext(
        category=category,
        account=account_for_customer(customer),
        incl_vat=bool(category.display_incl_vat),
    )


def amount_for_line(
    line: LeesbareRegel, customer: Customer, *, context: KlantPrijscontext | None = None
) -> Decimal | None:
    """Bedrag van één losse regel voor deze klant, of None zonder prijs.

    Waarheids-contract: exact hetzelfde pad als de regels in
    ``build_schedule_overview``, zodat een eenmalige extra nooit een ander
    bedrag toont dan diezelfde regel in de vaste bestelling. Geef ``context``
    mee om de klantgegevens niet per regel opnieuw op te halen. Muteert niets.
    """
    ctx = context or prijscontext_voor(customer)
    return _line_amount(line, ctx.category, ctx.account, incl_vat=ctx.incl_vat)


def _line_amount(
    line: LeesbareRegel,
    category: PriceCategory,
    account: CustomerAccount | None,
    *,
    incl_vat: bool,
) -> Decimal | None:
    """Het bedrag van één regel, of None als er geen prijs is.

    Volgt ``orders/services/order_create.py``: basisprijs plus opties plus een
    eventuele tekst-toeslag, en bij inclusief-btw-tonen eerst per stuk afronden
    en dan pas vermenigvuldigen. De optie-toeslag komt bewust uit
    ``_resolve_selected_options`` van de order-creatie zelf; een tweede
    berekening zou vroeg of laat een ander bedrag geven dan de factuur.
    """
    from orders.services.order_create import _resolve_selected_options

    product = line.product
    if product is None:
        # Vrije regel op een bestelling: geen product, dus geen prijs die
        # terugkomt. `_overzicht` houdt hem al tegen; dit is het vangnet.
        return None
    excl = resolve_price_for_account(product, category, account)
    if excl is None:
        return None

    option_ids = [
        int(item["id"])
        for item in (line.selected_options or [])
        if isinstance(item, dict) and str(item.get("id", "")).isdigit()
    ]
    try:
        _snapshot, options_total = _resolve_selected_options(product, option_ids, category, account)
    except Exception:  # noqa: BLE001 - optie niet meer beschikbaar: geen prijs tonen
        return None

    custom_text = line.custom_text or ""
    from pricing.services import tekst_toeslag

    # Zelfde regel als de orderregel: bij 100% korting is ook de tekst gratis.
    fee = tekst_toeslag(product, account) if custom_text.strip() else Decimal("0.00")
    unit_excl = excl + options_total + fee

    vat_rate = product.vat_category.rate if product.vat_category else Decimal("0")
    if incl_vat:
        return price_excl_to_incl(unit_excl, vat_rate) * line.quantity
    return (unit_excl * line.quantity).quantize(Decimal("0.01"))


#: Hoeveel afhaaldagen we maximaal doorschuiven op zoek naar een haalbare dag.
#: Een jaar aan wekelijkse runs is ruim; erboven is er iets anders mis en dan is
#: stilte gevaarlijker dan een lege uitkomst.
MAX_RUN_DATE_HOPS = 60


def first_confirmable_run_date(schedule: OrderSchedule) -> date | None:
    """De eerste afhaaldag die de klant echt kan krijgen, of None.

    Waarheids-contract: de teruggegeven datum ligt op het ritme van de
    herhaling, valt niet in een sluiting (die van het afhaalpunt bij afhalen, de
    tenantbrede bij bezorgen), en respecteert de besteltijd (de algemene van de
    bakkerij plus de ondergrens van het langzaamste product op de bestelling).
    Dit is de datum die op de kaart komt én de datum waarop de eerste bestelling
    wordt aangemaakt: die twee mogen nooit uit elkaar lopen.

    None betekent dat er binnen ``MAX_RUN_DATE_HOPS`` geen haalbare dag is; de
    caller moet dat als weigering behandelen, niet als "vandaag".
    """
    from announcements.services import blocking_period_end_for
    from orders.services.cutoff import _earliest_pickup_date
    from pricing.services import get_effective_cutoff
    from recurring_orders.schedule_helpers import first_run_after

    template = schedule.template
    if template is None:
        return None

    tenant = schedule.tenant
    customer = schedule.customer
    cutoff = get_effective_cutoff(tenant, customer.price_category, account_for_customer(customer))
    # Bewust alle regels, ook weekdag-sets: de strengste besteltijd telt.
    product_min = max(
        [line.product.effective_min_order_cutoff_days() or 0 for line in template.lines.all()],
        default=0,
    )
    effective_days = max(cutoff.order_cutoff_days, product_min)
    floor = _earliest_pickup_date(timezone.localtime(), cutoff.cutoff_time, effective_days)

    # Bij bezorgen is er geen afhaalpunt; `location=None` betekent voor
    # `blocking_period_end_for` "alleen tenantbrede sluitingen tellen", en dat is
    # precies de regel voor een bezorgafspraak. Dezelfde bron als de cron en
    # `closure_shift`, zodat de datum op de kaart en de datum waarop de eerste
    # bestelling ontstaat nooit uit elkaar lopen.
    location = template.pickup_location
    run_date = schedule.next_run_date
    for _ in range(MAX_RUN_DATE_HOPS):
        period_end = blocking_period_end_for(tenant, location, run_date)
        if period_end is None and run_date >= floor:
            return run_date
        boundary = floor - timedelta(days=1)
        if period_end is not None:
            boundary = max(boundary, period_end)
        try:
            run_date = first_run_after(
                frequency=schedule.frequency,
                weekday_mask=schedule.weekday_mask,
                interval_days=schedule.interval_days,
                from_date=run_date,
                until_date=boundary,
            )
        except ValueError:
            return None
    return None


def format_amount(amount: Decimal) -> str:
    """Bedrag als "12,50", zoals de rest van de mails het toont."""
    return f"{amount:.2f}".replace(".", ",")


def format_date_nl(value: date) -> str:
    """Datum als "vrijdag 4 september 2026"."""
    with translation_override("nl"):
        return date_format(value, "l j F Y")
