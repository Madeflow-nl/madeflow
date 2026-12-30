"""Het blok "Je vaste bestelling" op Mijn bestellingen (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_21).

Was een eigen pagina (Mijn herhalingen); die URL is nu een 301 naar
`account/bestellingen/#vaste-bestelling`, zodat links in al verstuurde mails blijven werken.
Het blok verschijnt zodra de klant een vaste bestelling heeft (rekening, incasso of als gast
geactiveerd); de knoppen en de API (`recurring_orders/views*.py`) scopen op tenant en klant.

Prijzen in het overzicht zijn LIVE (`Product` is source of truth via een bulk-
lookup op `ProductPrice` per `(product, category)`-paar). Variants vallen
terug op de parent's prijs. Disclaimer onder elke schedule-card maakt de
indicatieve-aard expliciet.

Leest regels uit `OrderSchedule.template` (`ScheduleTemplate.lines`). Schedules zonder
template krijgen een warning-card; de regels worden niet gerenderd.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Prefetch, Q
from django.http import HttpRequest, HttpResponse, HttpResponsePermanentRedirect
from django.urls import reverse
from django.utils import formats, timezone, translation
from django.utils.dates import WEEKDAYS
from django.utils.translation import gettext as _

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
from core.logging import get_logger
from customers.models import Customer
from orders.models import PickupLocation
from orders.services.shipping_address import shipping_address_lines_for_template
from pricing.utils import price_excl_to_incl
from products.models import PriceCategory, Product, ProductPrice
from recurring_orders.models import (
    OrderSchedule,
    ScheduleExtraLine,
    ScheduleOrderLink,
    ScheduleTemplateLine,
)
from shop.views.recurring_levering import annoteer_levering

logger = get_logger(__name__)


def _bulk_resolve_prices(
    schedules: list[OrderSchedule],
    category: PriceCategory,
    account: CustomerAccount | None = None,
) -> dict[int, Decimal | None]:
    """Bulk-lookup van directe + parent-fallback prijzen voor alle template-lines.

    Vermijdt N+1: één query voor (product_ids + parent_ids, category, is_available=True).
    Variants zonder eigen ProductPrice vallen terug op de parent. Misses (bv. een
    afgeleide categorie zonder gematerialiseerde prijs) gaan via `resolve_price`,
    zodat de variant-/afgeleide-logica niet afwijkt van de canonieke resolver
    (geen tweede prijs-pad). De resolve-fallback is begrensd tot het aantal misses
    (normaal 0 omdat afgeleide prijzen gematerialiseerd zijn), dus geen N+1.

    Leest uit `schedule.template.lines` (ScheduleTemplateLine) sinds COMMIT_7.
    Schedules met `template=NULL` worden overgeslagen.
    """
    product_ids: set[int] = set()
    parent_by_product: dict[int, int] = {}

    def _onthoud(product_id: int, parent_id: int | None) -> None:
        product_ids.add(product_id)
        if parent_id is not None:
            product_ids.add(parent_id)
            parent_by_product[product_id] = parent_id

    for schedule in schedules:
        # Eenmalige extra's tellen mee: ze staan straks op dezelfde kaart en
        # mogen geen tweede prijs-pad krijgen.
        for extra in getattr(schedule, "open_extras", []):
            _onthoud(extra.product_id, extra.product.parent_id)
        if schedule.template is None:
            continue
        for line in _kaart_regels(schedule):
            _onthoud(line.product_id, line.product.parent_id)

    direct_prices: dict[int, Decimal] = dict(
        ProductPrice.objects.filter(
            product_id__in=product_ids,
            category=category,
            is_available=True,
        ).values_list("product_id", "price")
    )

    resolved: dict[int, Decimal | None] = {}
    for pid in product_ids:
        price = direct_prices.get(pid)
        if price is None and pid in parent_by_product:
            price = direct_prices.get(parent_by_product[pid])
        resolved[pid] = price

    # Safety-net: misses (geen directe + geen parent-prijs) via de canonieke
    # resolver. Vangt o.a. een afgeleide categorie zonder gematerialiseerde prijs
    # (resolve_price berekent dan vanaf de bron). Begrensd tot de misses.
    missing_ids = [pid for pid, price in resolved.items() if price is None]
    if missing_ids:
        from pricing.services import resolve_price

        products_by_id = {
            p.id: p
            # tenant-unscoped: ids uit tenant-gescoopte schedules
            for p in Product.objects.filter(id__in=missing_ids).select_related("parent")
        }
        for pid in missing_ids:
            product = products_by_id.get(pid)
            if product is not None:
                resolved[pid] = resolve_price(product, category)

    # Persoonlijke klantkorting eroverheen op alle resolved prijzen (zowel het
    # bulk- als het fallback-pad), één keer aan het eind. None-entries blijven
    # None; zonder korting blijft alles ongewijzigd.
    if account is not None:
        from pricing.services import apply_account_discount

        resolved = {pid: apply_account_discount(price, account) for pid, price in resolved.items()}

    return resolved


def _schedules_voor_klant(tenant: Any, account: Any) -> list[Any]:
    """De herhalingen die deze klant op zijn pagina hoort te zien.

    Waarheids-contract: actieve herhalingen, plus herhalingen die nog op de
    bevestiging van een machtiging wachten. Dat tweede staat bewust op inactief
    (er wordt nog niets gebakken), maar zonder die tak lijkt een net aangemaakte
    aanvraag verdwenen. Elke teruggegeven schedule draagt `wacht_op_bevestiging`
    en `status_label`, zodat de kaart de knoppen kan verbergen die op een
    stilstaande afspraak geen betekenis hebben.

    De wacht-stand komt van de rij zelf (`awaiting_confirmation`), niet van een
    join met het mandaat. Dat is niet alleen een query minder: een tweede
    aanvraag van dezelfde klant krijgt geen eigen mandaat-rij (één machtiging
    dekt al zijn vaste bestellingen), en was langs die join dus onzichtbaar.

    Retourtype is bewust `list[Any]`: deze view hangt er verderop nog
    view-attributen aan (`live_price`, `edit_init_id`, `edit_initial_lines`) die
    niet op het model staan. Dat is bestaand patroon in dit bestand; een strakker
    type zou die regels laten struikelen zonder dat er iets aan de hand is.
    """
    from recurring_orders.services.schedule_state import schedule_state

    schedules = list(
        OrderSchedule.objects.for_tenant(tenant)
        .filter(customer=account.customer)
        # Actief, of wachtend op de bevestiging van een machtiging. Dat tweede
        # is bewust inactief (er wordt nog niet gebakken), maar de klant moet
        # wel zien dat zijn aanvraag bestaat; anders lijkt hij verdwenen.
        .filter(Q(is_active=True) | Q(awaiting_confirmation=True))
        .select_related(
            "template_order",
            "template",
            "template__pickup_location",
        )
        .prefetch_related(
            Prefetch(
                "template__lines",
                queryset=ScheduleTemplateLine.objects.select_related(
                    "product", "product__vat_category"
                ).order_by("id"),
            ),
            # Eenmalige extra's die nog open staan: ze horen bij de eerstvolgende
            # afhaal, dus ze komen mee in dezelfde ronde als de template-regels.
            Prefetch(
                "extra_lines",
                queryset=ScheduleExtraLine.objects.for_tenant(tenant)
                .filter(consumed_at__isnull=True)
                .select_related("product", "product__vat_category")
                .order_by("id"),
                to_attr="open_extras",
            ),
        )
        .order_by("next_run_date")
    )

    # Wachtend op de bevestiging van een machtiging: de herhaling bestaat wel maar
    # staat stil tot de klant de mail heeft geopend en de eerste keer betaald. De
    # kaart toont dan geen actieknoppen, want er valt nog niets te pauzeren.
    for schedule in schedules:
        toestand = schedule_state(schedule)
        schedule.wacht_op_bevestiging = toestand.wacht
        schedule.status_label = _klant_label(toestand)
        schedule.gepauzeerd = toestand.gepauzeerd
        schedule.hervat_tekst = _hervat_tekst(schedule) if toestand.gepauzeerd else ""

    return schedules


_PAUZE_FORMAAT = {"en": "j F", "de": "j. F", "fr": "j F"}


def _klant_label(toestand: Any) -> str:
    """De statuschip van de kaart in de actieve taal; NL woordelijk `klant_label`.

    `schedule_state` houdt zijn NL-label (ook voor het bakkerspaneel); hier alleen weergave.
    Gestopt komt op deze kaart niet voor (alleen lopend of wachtend), dus blijft als bron staan.
    """
    taal = translation.get_language() or "nl"
    if toestand.gepauzeerd and toestand.gepauzeerd_tot is not None and taal in _PAUZE_FORMAAT:
        datum = formats.date_format(toestand.gepauzeerd_tot, _PAUZE_FORMAAT[taal])
        return _("Gepauzeerd tot %(datum)s") % {"datum": datum}
    if toestand.wacht:
        return _("Wacht op jou")
    return str(toestand.klant_label)


def _kaart_regels(schedule: Any) -> list[Any]:
    """De regels op de kaart: de vaste bestelling als geheel (`regels_voor.alleen_gedeeld`).

    Filtert op de geprefetchte `template__lines`, dus geen extra query. Heeft elke dag
    van het ritme een eigen set, dan geldt het geheel op geen enkele dag: dan leeg, en
    `_dag_sets` toont per dag wat er komt (koude blik Fase B, bevinding 7).
    """
    from recurring_orders.services.regels_voor import alleen_gedeeld

    if schedule.template is None:
        return []
    sets = {r.weekday for r in schedule.template.lines.all() if r.weekday is not None}
    dagen = set(schedule.weekday_mask or [])
    if dagen and dagen <= sets:
        return []
    return alleen_gedeeld(schedule.template.lines.all())


def _dag_sets(schedule: Any) -> list[str]:
    """Per weekdag met een eigen set een hele zin: "Op dinsdag: 2x Croissant, 1x Desem."

    Uit de geprefetchte regels; leeg zonder weekdag-sets (de gewone vaste bestelling). Zin en
    weekdag in de actieve taal (Django-weekdagnamen, NL "dinsdag"); productnamen letterlijk.
    """
    if schedule.template is None:
        return []
    per_dag: dict[int, list[str]] = {}
    for r in schedule.template.lines.all():
        if r.weekday is not None:
            per_dag.setdefault(r.weekday, []).append(f"{r.quantity}x {r.product.name}")
    return [
        _("Op %(dag)s: %(regels)s.") % {"dag": WEEKDAYS[d], "regels": ", ".join(regels)}
        for d, regels in sorted(per_dag.items())
    ]


def _hervat_tekst(schedule: Any) -> str:
    """De dag van de eerste levering als de klant nu op Hervat drukt, voor de bevestiging.

    Zelfde bron als `resume_schedule` (`ritme_start.eerste_dag_na_hervatten`); de
    server rekent bij de klik opnieuw. Leeg als er geen dag te vinden is.
    """
    from recurring_orders.services.levering_preview import dag_datum_taal
    from recurring_orders.services.ritme_start import GeenStartdagError, eerste_dag_na_hervatten

    try:
        dag = min(eerste_dag_na_hervatten(schedule), schedule.next_run_date)
    except GeenStartdagError:
        dag = schedule.next_run_date
    # In de taal van de klant, zoals de bevestiging eromheen (61T014).
    return dag_datum_taal(dag)


def _annoteer_regelprijzen(
    schedules: list[Any], prices: dict[int, Decimal | None], category: Any, customer: Any
) -> None:
    """Hang per template-regel `live_price` (stukprijs) en `regel_totaal` aan.

    Waarheids-contract: zonder prijs (geen categorie of geen ProductPrice) zijn
    beide None, de kaart toont dan "Prijs op aanvraag". Bij display_incl_vat
    rekent de stukprijs om via `price_excl_to_incl`. `regel_totaal` is die
    stukprijs maal het aantal; heeft de regel een optie of een tekst, dan komt
    hij uit `amount_for_line` (met optie- en teksttoeslag), zodat de kaart
    hetzelfde bedrag toont als het bakkerspaneel, de mail en de bestelling.
    Alleen die regels kosten eigen queries. Muteert alleen view-attributen.
    """
    from recurring_orders.services.mandate_overview import amount_for_line, prijscontext_voor

    incl_vat = bool(category.display_incl_vat) if category is not None else False
    context = None
    for schedule in schedules:
        if schedule.template is None:
            continue
        for line in _kaart_regels(schedule):
            prijs = prices.get(line.product_id)
            if prijs is not None and incl_vat and line.product.vat_category is not None:
                prijs = price_excl_to_incl(prijs, line.product.vat_category.rate)
            line.live_price = prijs
            if prijs is None:
                line.regel_totaal = None
            elif line.selected_options or (line.custom_text or "").strip():
                context = context or prijscontext_voor(customer)
                line.regel_totaal = amount_for_line(line, customer, context=context)
            else:
                line.regel_totaal = prijs * line.quantity


def _annoteer_extras(
    schedules: list[Any], prices: dict[int, Decimal | None], category: Any
) -> None:
    """Hang per kaart de eenmalige extra's, de bedragen en de afhaaldag aan.

    Waarheids-contract: de prijzen komen uit dezelfde bulk-lookup als de
    template-regels, dus een extra kost op de kaart precies wat diezelfde regel
    in de vaste bestelling zou kosten. `extra_totaal` telt alleen regels met een
    prijs; `volgende_keer_totaal` is template plus extra's. `gaat_mee_met` is de
    afhaal waar een open extra aan hangt; de state A/B/C komt uit
    `recurring_levering.annoteer_levering`. Muteert alleen view-attributen.
    """
    from recurring_orders.services.extra_lines import extra_gaat_mee_met

    incl_vat = bool(category.display_incl_vat) if category is not None else False
    for schedule in schedules:
        extras = list(getattr(schedule, "open_extras", []))
        extra_totaal = Decimal("0.00")
        for extra in extras:
            prijs = prices.get(extra.product_id) if category is not None else None
            if prijs is not None and incl_vat and extra.product.vat_category is not None:
                prijs = price_excl_to_incl(prijs, extra.product.vat_category.rate)
            extra.live_price = prijs
            extra.regel_totaal = None if prijs is None else prijs * extra.quantity
            if extra.regel_totaal is not None:
                extra_totaal += extra.regel_totaal

        template_totaal = Decimal("0.00")
        if schedule.template is not None:
            for line in _kaart_regels(schedule):
                if line.regel_totaal is not None:
                    template_totaal += line.regel_totaal

        schedule.extra_totaal = extra_totaal
        schedule.volgende_keer_totaal = template_totaal + extra_totaal
        gaat_mee_met = extra_gaat_mee_met(schedule)
        schedule.gaat_mee_met = gaat_mee_met


def _annoteer_klaarstaande_afhalen(schedules: list[Any], tenant: Any, vandaag: date) -> None:
    """Hang per kaart de afhalen aan die al als bestelling klaarstaan.

    Verzet de klant zijn vaste dag naar een dag binnen dezelfde ritme-periode,
    dan verhuist de bestelling die daar al klaarstaat mee (zie
    `recurring_orders.services.template_edit.update_next_run_date`). Dat hoort de
    klant vooraf te lezen, niet achteraf te merken.

    Per afhaal komt mee: de datum, het ordernummer en of de bestelling nog te
    wijzigen is. Meer heeft het paneel niet nodig: het kiest dezelfde bestelling
    als de server door af te tellen welke het dichtst bij de gekozen dag ligt, en
    of die dichter ligt dan de eerstvolgende geplande keer. Puur datums
    vergelijken, geen ritme-kennis in de browser, dus paneel en server kunnen
    niet uit elkaar lopen. Een lege lijst betekent dat er niets klaarstaat.

    Een bulk-query voor alle kaarten samen, geen query per kaart.
    """
    from recurring_orders.services.levering import levering_te_wijzigen
    from recurring_orders.services.order_link import VERVALLEN_ORDER_STATUSSEN, afhaaldag

    per_schedule: dict[int, list[dict[str, Any]]] = {schedule.id: [] for schedule in schedules}
    if not per_schedule:
        return
    links = (
        ScheduleOrderLink.objects.filter(
            schedule__tenant=tenant,
            schedule_id__in=per_schedule.keys(),
            run_date__gte=vandaag,
        )
        # Dezelfde grens als `klaarstaande_afhalen()` server-side hanteert. Zonder
        # dit filter belooft het paneel een verhuizing voor een bestelling die al
        # geannuleerd is (een sluiting laat de link staan), en gebeurt er daarna
        # niets.
        .exclude(order__status__in=VERVALLEN_ORDER_STATUSSEN)
        .select_related("order")
        .order_by("run_date")
    )
    for link in links:
        per_schedule[link.schedule_id].append(
            {
                # De echte afhaaldag: dezelfde maat als `dichtstbijzijnde_afhaal`
                # op de server, ook als de bakker de bestelling al verzette.
                "run_date": afhaaldag(link).isoformat(),
                "order_number": link.order.order_number or "",
                "movable": levering_te_wijzigen(link.order),
            }
        )
    for schedule in schedules:
        schedule.klaarstaande_afhalen = per_schedule[schedule.id]
        schedule.klaarstaande_afhalen_id = f"rec-pending-{schedule.id}"


def shop_recurring_orders(request: HttpRequest) -> HttpResponse:
    """Oude pagina Mijn herhalingen: vaste doorverwijzing naar het blok op Mijn bestellingen.

    Vast pad (geen parameter uit het verzoek), dus geen open redirect. Inloggen regelt het doel.
    """
    return HttpResponsePermanentRedirect(reverse("shop-orders") + "#vaste-bestelling")


def vaste_bestelling_context(account: CustomerAccount, tenant: Any) -> dict[str, Any]:
    """De context voor het blok "Je vaste bestelling": kaarten met prijzen, extra's en levering.

    Contract: alleen de vaste bestellingen van deze klant binnen deze tenant
    (`_schedules_voor_klant`). Geen vaste bestelling: `schedules` is leeg en de pagina toont
    het blok niet; de rest (prijzen, locaties) wordt dan ook niet opgehaald.
    """
    schedules = _schedules_voor_klant(tenant, account)
    if not schedules:
        return {"schedules": []}

    # PriceCategory voor live-prijs (via Customer, 1 query met select_related)
    customer = (
        # tenant-unscoped: account komt uit get_customer_account; shop_orders controleert account.tenant vóór deze context.
        Customer.objects.select_related("price_category")
        .filter(pk=account.customer_id)
        .first()
    )
    price_category: PriceCategory | None = customer.price_category if customer else None

    # Log schedules zonder template (warning-card in UI; klant ziet "neem contact op")
    for schedule in schedules:
        if schedule.template is None:
            logger.warning(
                "schedule_missing_template",
                extra={
                    "schedule_id": schedule.id,
                    "tenant": tenant.id,
                    "customer_id": account.customer_id,
                },
            )

    # Bulk-lookup + annoteer line.live_price (None = "Prijs op aanvraag").
    # ProductPrice.price is ALTIJD ex BTW opgeslagen; voor B2C-categories
    # (display_incl_vat=True) tonen we incl door per line te converteren via
    # de canonieke `price_excl_to_incl` helper. Patroon volgt webshop_catalog
    # serializer (zie ADR-pricing / api/serializers/webshop_catalog.py).
    prices: dict[int, Decimal | None] = {}
    if price_category is not None and schedules:
        prices = _bulk_resolve_prices(schedules, price_category, account)
    elif schedules:
        # Beslispunt-log: zonder prijs-categorie krijgen alle schedules lege
        # prijzen ("Prijs op aanvraag"). Tenant + request-id gratis via de filter.
        logger.info("recurring_no_price_category", customer_id=account.customer_id)
    _annoteer_regelprijzen(schedules, prices, price_category, customer)

    # Overgeslagen leveringen (uitzonderingen) in één query voor alle kaarten (COMMIT_18).
    from recurring_orders.services.overgeslagen import zet_overgeslagen

    zet_overgeslagen(schedules, tenant)

    # Eenmalige extra's: dezelfde prijzen, plus de bedragen en de afhaaldag voor de kaart.
    _annoteer_extras(schedules, prices, price_category)

    _annoteer_klaarstaande_afhalen(schedules, tenant, timezone.localdate())

    # Welke levering de knoppen raken (states A/B/C), uit dezelfde bron als de server.
    annoteer_levering(schedules, tenant, price_category=price_category)

    # Initial-lines per schedule voor de inline edit-component (Alpine consumeert dit als JSON).
    for schedule in schedules:
        # Een bezorgafspraak heeft geen afhaalpunt. Zonder deze twee velden zet de
        # kaart een lege "Locatie: " neer en biedt het bewerkpaneel een
        # afhaalpunt-keuzelijst aan die de server daarna weigert.
        schedule.is_bezorging = (
            schedule.template is not None and schedule.template.fulfilment_type == "delivery"
        )
        regels = (
            shipping_address_lines_for_template(schedule.template)
            if schedule.is_bezorging and schedule.template is not None
            else []
        )
        # Als één string en niet als lijst: de template zou er anders een lus van
        # moeten maken, en de formatter zet de komma's dan op een eigen regel met
        # een spatie ervoor. Lijmen doen we in Python, niet in HTML.
        schedule.bezorgadres_regel = ", ".join(regels) if regels else _("nog niet bekend")
        schedule.edit_init_id = f"rec-init-{schedule.id}"
        schedule.edit_weekday_mask_json = list(schedule.weekday_mask or [])
        schedule.dag_sets = []
        schedule.dagsets_hint = ""
        if schedule.template is None:
            schedule.edit_initial_lines = []
            schedule.kaart_regels = []
            continue
        schedule.kaart_regels = _kaart_regels(schedule)
        schedule.dag_sets = _dag_sets(schedule)
        # Bewerken begint bij het geheel; geldt dat nergens, bij de set van de volgende keer.
        from recurring_orders.services.regels_voor import dagsets_hint, geheel_bron

        bewerk_regels = geheel_bron(schedule, schedule.template.lines.all())
        schedule.dagsets_hint = dagsets_hint(schedule, schedule.template.lines.all())
        for line in bewerk_regels:
            line.kaart_extra = _regel_extra(line)
        schedule.edit_initial_lines = [
            {
                "line_id": line.pk,
                "product_id": line.product_id,
                "name": line.product.name,
                "quantity": line.quantity,
                # Stukprijs mét optie- en teksttoeslag, zoals de kaart (E2E 3 okt).
                "unit_price_eur": _stukprijs(line),
                "image_url": line.product.image_small_url or "",
                # Alleen-lezen onder de naam: Wijzig houdt opties en tekst vast.
                "extra": _regel_extra(line),
            }
            for line in bewerk_regels
        ]

    # COMMIT_21: tenant-locaties voor locatie-dropdown in edit-paneel
    # COMMIT_22: + open_days zodat UI weekday-chips kan grijs-uitzetten waar locatie dicht is
    # Tijdelijke locaties (met periode) kunnen geen vaste bestelling dragen.
    locations = list(
        PickupLocation.objects.for_tenant(tenant)
        .filter(available_from__isnull=True, available_until__isnull=True)
        .values("id", "name", "open_days")
        .order_by("name")
    )

    return {"schedules": schedules, "tenant_locations": locations}


def _regel_extra(line: Any) -> str:
    """Opties en tekst van een vaste regel als één regel ("Gesneden, tekst: Voor Els").

    Optienamen en de tekst van de klant blijven letterlijk; alleen "tekst:" volgt de taal.
    """
    delen = [
        str(o.get("name", ""))
        for o in (line.selected_options or [])
        if isinstance(o, dict) and o.get("name")
    ]
    if line.custom_text:
        delen.append(_("tekst: %(tekst)s") % {"tekst": line.custom_text})
    return ", ".join(delen)


def _stukprijs(line: Any) -> str:
    """De stukprijs zoals de kaart hem rekent: regeltotaal (met toeslag) gedeeld door het aantal."""
    totaal = getattr(line, "regel_totaal", None)
    if totaal is not None and line.quantity:
        return f"{(totaal / line.quantity).quantize(Decimal('0.01'))}"
    prijs = getattr(line, "live_price", None)
    return str(prijs) if prijs is not None else "0.00"
