"""Beschikbare-data endpoints en checkout-config voor de webshop.

``available_dates``: lijst van afhaaldatums op basis van tenant cutoff +
locatie-open_days. ``checkout_config``: alles wat de checkout-frontend nodig
heeft (verzendkosten, BTW-tarieven, betaalmethoden, drempels, vakantie).

Helpers ``_get_*_open_days`` blijven hier omdat ze door beide endpoints
gebruikt worden. ``_is_pickup_date_available`` (gebruikt door
``create_order_view``) leeft in ``webshop_order.py`` en wordt hier
geïmporteerd voor de cross-validatie.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.utils import timezone
from django.utils.translation import gettext
from django_ratelimit.decorators import ratelimit
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

from accounts.models import CustomerAccount
from accounts.utils import get_customer_account
from announcements.services import blocked_dates_for
from api.serializers.webshop_dates import ProductsQuerySerializer
from core.models import Tenant
from core.services.bestelproces import shipping_fee_for_display
from orders.models import PickupLocation
from orders.services.available_dates import (
    ProductDateAvailability,
    get_available_dates,
    product_availability_for_dates,
)
from orders.services.boeking import volle_boekingsdagen
from orders.services.capacity_webshop import webshop_capacity_payload
from orders.services.kleine_bestelling import toeslag_voor_weergave
from orders.services.passende_dag import (
    MAX_DAGEN,
    cap_problemen_op_dag,
    volle_dagen_voor_mandje,
)
from orders.services.slot_availability import full_booked_dates
from orders.services.verzenddag import verzend_config
from pricing.services import (
    CutoffResult,
    get_effective_cutoff,
    get_effective_fulfilment_mode,
    get_effective_payment_methods,
    get_effective_thresholds,
)
from products.models import PriceCategory, Product, VatCategory
from products.services.dough_hold import bestaande_holder_id
from shop.services.boeklink import boeking_keuzes


def _resolve_account_and_category(
    request: Request, tenant: Tenant
) -> tuple[CustomerAccount | None, PriceCategory | None]:
    """Resolve het actieve account + bijbehorende prijscategorie voor de cascade.

    Geen actief account -> default-categorie van de tenant (zoals de cascade-
    fallback elders). Gedeeld door available_dates en checkout_config.
    """
    account = get_customer_account(request)
    if account and account.is_active:
        return account, account.customer.price_category
    return None, PriceCategory.objects.filter(tenant=tenant, is_default=True).first()


def _resolve_location(location_id_str: str | None, tenant: Tenant) -> PickupLocation | None:
    """Resolve a location-id query param to a tenant-scoped active PickupLocation, or None."""
    if not location_id_str:
        return None
    try:
        location_id = int(location_id_str)
    except (ValueError, TypeError):
        return None
    location: PickupLocation | None = (
        PickupLocation.objects.for_tenant(tenant).filter(pk=location_id, is_active=True).first()
    )
    return location


def _get_open_days_for_pickup_location(location: PickupLocation | None) -> list[int] | None:
    """Get open_days from a PickupLocation instance, or None."""
    if location and location.open_days:
        return list(location.open_days)
    return None


def _get_open_days_for_location(location_id_str: str | None, tenant: Tenant) -> list[int] | None:
    """Get open_days for a location ID, or None if not found/invalid."""
    return _get_open_days_for_pickup_location(_resolve_location(location_id_str, tenant))


def _get_union_open_days(tenant: Tenant) -> list[int] | None:
    """Get union of open_days across all active locations.

    Returns None (= all days) if any location has no open_days set,
    since that means it's open every day.
    """
    locations = PickupLocation.objects.for_tenant(tenant).filter(is_active=True)
    if not locations.exists():
        return None

    all_days: set[int] = set()
    for loc in locations:
        if not loc.open_days:
            return None
        all_days.update(loc.open_days)

    return sorted(all_days) if all_days else None


def _filter_union_period(locations: list[PickupLocation], dates: list[date]) -> list[date]:
    """Houd in de "alle locaties"-weergave alleen datums waarop een locatie open is.

    Aanvulling op ``_get_union_open_days``: die kent alleen weekdagen. Heeft een
    actieve locatie een beschikbaarheidsperiode, dan telt een datum pas mee als
    minstens één actieve locatie er echt open is (``is_open_on``). Zonder
    tijdelijke locaties verandert er niets (geen extra filter).
    """
    if not any(loc.is_temporary for loc in locations):
        return dates
    return [d for d in dates if any(loc.is_open_on(d) for loc in locations)]


def _extra_hours_for_location(location: PickupLocation, dates: list[date]) -> dict[date, Any]:
    """De extra open dagen van ``location`` binnen ``dates``, met hun tijden."""
    return {
        d: location.extra_open_days[d.isoformat()] for d in dates if location.is_extra_open_on(d)
    }


def _union_extra_days(
    locations: list[PickupLocation], cutoff: CutoffResult, blocked: dict[date, str]
) -> dict[date, Any]:
    """Extra open dagen over alle actieve locaties, voor de "alle locaties"-weergave.

    Per locatie met extra dagen draait dezelfde motor (cutoff, sluitingen, periode),
    zodat hier geen tweede definitie van "kan op die dag" ontstaat. Geen queries:
    de extra dagen staan op de locatie. Bij dezelfde datum op twee locaties winnen
    de tijden van de eerste.
    """
    extra: dict[date, Any] = {}
    for loc in locations:
        if not loc.extra_open_days:
            continue
        loc_dates = get_available_dates(
            cutoff_time=cutoff.cutoff_time,
            open_days=_get_open_days_for_pickup_location(loc),
            order_cutoff_days=cutoff.order_cutoff_days,
            blocked_dates=set(blocked),
            location=loc,
        )
        for d, hours in _extra_hours_for_location(loc, loc_dates).items():
            extra.setdefault(d, hours)
    return extra


def _date_items(dates: list[date], extra: dict[date, Any]) -> list[dict[str, object]]:
    """``available_dates``-items; een extra open dag draagt zijn tijden in ``extra_open``.

    De kalender (``calendar-utils.js``) leest ``extra_open`` van het item zelf en
    markeert de dag, zonder dat elke aanroeper een tweede lijst hoeft door te geven.
    """
    items: list[dict[str, object]] = []
    for d in dates:
        item: dict[str, object] = {"date": d.isoformat(), "day": d.strftime("%A")}
        if d in extra:
            item["extra_open"] = {"from": extra[d]["from"], "until": extra[d]["until"]}
        items.append(item)
    return items


def _extra_open_dates(extra: dict[date, Any], dates: list[date]) -> list[dict[str, str]]:
    """``extra_open_dates`` voor de respons: alleen extra dagen die ook kiesbaar zijn."""
    kiesbaar = set(dates)
    return [
        {"date": d.isoformat(), "from": hours["from"], "until": hours["until"]}
        for d, hours in sorted(extra.items())
        if d in kiesbaar
    ]


def _apply_full_dates(
    tenant: Tenant,
    location: PickupLocation | None,
    dates: list[date],
    blocked: dict[date, str],
) -> tuple[list[date], set[date]]:
    """Markeer volgeboekte dagen als geblokkeerd ("Volgeboekt") en filter ze uit.

    Muteert ``blocked`` (zodat ze in closed_dates met reden verschijnen) en geeft de
    beschikbare datums terug zonder de volle dagen, plus de set volle dagen (voor
    het ``vol``-veld). No-op zonder gekozen locatie.
    """
    if location is None:
        return dates, set()
    full = full_booked_dates(tenant, location, dates)
    if not full:
        return dates, set()
    blocked.update(full)
    return [d for d in dates if d not in full], set(full)


def _pickup_dates_and_blocked(
    tenant: Tenant,
    location_param: str | None,
    location: PickupLocation | None,
    cutoff: CutoffResult,
) -> tuple[list[date], dict[date, str], set[date], dict[date, Any]]:
    """Afhaaldatums, gesloten dagen, volle dagen en extra open dagen voor ``?location``.

    ``location`` is de al geresolvede ``location_param`` (None bij geen of een
    ongeldige parameter).

    Gedeeld door ``available_dates`` en ``checkout_config``. Met een locatie gelden
    haar open dagen en beschikbaarheidsperiode; zonder locatie de unie over alle
    actieve locaties. Volgeboekte dagen komen in ``blocked`` met reden erbij en
    staan ook los in de derde waarde (de volle tijdsblok-dagen). De vierde waarde
    zijn de extra open dagen (datum -> tijden) die in de datums zitten
    (docs/features/extra-openingsdag.md).
    """
    if location_param:
        open_days = _get_open_days_for_pickup_location(location)
    else:
        open_days = _get_union_open_days(tenant)
    blocked = blocked_dates_for(tenant, location)
    dates = get_available_dates(
        cutoff_time=cutoff.cutoff_time,
        open_days=open_days,
        order_cutoff_days=cutoff.order_cutoff_days,
        blocked_dates=set(blocked),
        location=location,
    )
    if location_param:
        extra = _extra_hours_for_location(location, dates) if location is not None else {}
    else:
        locations = list(PickupLocation.objects.for_tenant(tenant).filter(is_active=True))
        dates = _filter_union_period(locations, dates)
        extra = _union_extra_days(locations, cutoff, blocked)
        dates = sorted(set(dates) | set(extra))
    dates, full = _apply_full_dates(tenant, location, dates, blocked)
    return dates, blocked, full, extra


def eigen_holder(request: Request) -> str | None:
    """Wie deze bezoeker als deeg-vasthouder is, zodat zijn eigen hold zijn teller niet drukt.

    Alleen met de pot-vlag aan (zoals ``webshop_order.py``); zonder vlag zijn er
    geen holds. Schrijft niets in de sessie.
    """
    if not request.tenant.dough_pool_enabled:
        return None
    return bestaande_holder_id(request.session)


def _resolve_mandje_regels(request: Request) -> list[tuple[int, int]]:
    """De ``aantallen``-paren uit de querystring (leeg = oude kar, oude respons)."""
    serializer = ProductsQuerySerializer(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    return serializer.mandje_regels()


def _vol_voor_mandje_fields(
    regels: list[tuple[int, int]],
    dates: list[date],
    tenant: Tenant,
    account: CustomerAccount | None,
    requested_date: date | None = None,
) -> dict[str, object]:
    """``vol_voor_mandje`` en ``voorstel_dag`` voor de eerste ``MAX_DAGEN`` open dagen.

    Waarheids-contract: dezelfde toets als de muur bij het plaatsen
    (``orders/services/passende_dag.py``), dus een dag die hier niet vol heet
    laat het plaatsen door op dezelfde data. Zonder ``aantallen`` niets (oude
    respons). ``voorstel_dag`` is de eerste open dag waarop alles past, of None.
    Met een gevraagde dag erbij ook ``capacity_problems`` voor die dag, in de
    klant-veilige vorm van de weigering (geen pot, geen kilo's).
    """
    if not regels:
        return {}
    kandidaten = dates[:MAX_DAGEN]
    klant = account.customer if account is not None else None
    vol = volle_dagen_voor_mandje(tenant, regels, kandidaten, klant)
    voorstel = next((d for d in kandidaten if d not in vol), None)
    velden: dict[str, object] = {
        "vol_voor_mandje": [d.isoformat() for d in kandidaten if d in vol],
        "voorstel_dag": voorstel.isoformat() if voorstel else None,
    }
    if requested_date is not None:
        problemen = cap_problemen_op_dag(tenant, regels, requested_date, klant)
        velden["capacity_problems"] = webshop_capacity_payload(
            problemen, [{"product_id": pid} for pid, _n in regels], tenant
        )
    return velden


def _resolve_cart_query(request: Request, tenant: Tenant) -> tuple[list[Product], date | None]:
    """Resolve de mandje-querystring: tenant-scoped producten + optionele datum.

    Leeg/ongeldig of geen geldige tenant-producten -> lege lijst (de endpoints
    voegen dan niets toe, backward compatible). ``select_related("parent")`` zodat
    de variant->parent-fallback in ``is_available_on`` geen N+1 introduceert.
    """
    serializer = ProductsQuerySerializer(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    requested_date = serializer.requested_date()
    ids = serializer.cart_product_ids()
    if not ids:
        return [], requested_date
    products = list(
        Product.objects.for_tenant(tenant)
        .select_related("parent")
        .filter(pk__in=ids, is_active=True)
    )
    return products, requested_date


def _cart_capacity_fields(
    products: list[Product],
    requested_date: date | None,
    tenant: Tenant,
    holder: str | None = None,
) -> dict[str, object]:
    """Cap-restant per mandje-product voor één datum, of ``{}`` zonder datum.

    Waarheids-contract: dit is het aantal dat er op die dag NOG bij kan, uit
    dezelfde motor die de catalogus-badge voedt (``get_bulk_availability``), dus
    de webshop belooft nooit meer dan de checkout toelaat. Producten zonder cap
    op enige laag komen niet in de lijst voor (onbeperkt is geen getal).

    Let op: varianten van hetzelfde cap-product DELEN de planningslagen (dag,
    week, periode, deegpot zitten op de ``capacity_root``), maar niet de voorraad:
    die is per variant (sinds 28 sep 2026). Het restant van een variant is dus
    het minimum van zijn eigen voorraad en het gedeelde root-restant; wie de mand
    tegen dat gedeelde deel afzet moet per root optellen. De harde muur bij het
    indienen blijft hoe dan ook staan. *holder* (``eigen_holder``) houdt het deeg
    dat deze bezoeker zelf vasthoudt buiten de aftrek.
    """
    if not products or requested_date is None:
        return {}
    from products.services.availability import get_bulk_availability

    info_map = get_bulk_availability([p.pk for p in products], requested_date, tenant, holder)
    rows = [
        {
            "product_id": product.pk,
            "name": product.name,
            "available": info.available,
            "capacity": info.capacity,
            "low_stock": info.low_stock,
            "sold_out": info.is_sold_out,
        }
        for product in products
        if (info := info_map.get(product.pk)) is not None
    ]
    return {"cart_capacity": {"date": requested_date.isoformat(), "products": rows}}


def _iso_of_none(d: date | None) -> str | None:
    return d.isoformat() if d is not None else None


def _availability_fields(result: ProductDateAvailability) -> dict[str, object]:
    """Serialiseer het service-resultaat naar de respons-velden (#19).

    ``product_blocks`` is gestructureerd (naam + available_days), geen voorgekookte
    zin; de frontend maakt de reden-tekst zelf op.
    """
    product_blocks = [
        {
            "date": d.isoformat(),
            "products": [
                {
                    "name": block.name,
                    "available_days": block.available_days,
                    "available_from": _iso_of_none(block.available_from),
                }
                for block in blockers
            ],
        }
        for d, blockers in sorted(result.blocks_by_date.items())
    ]
    cart_products = [
        {
            "product_id": conflict.product_id,
            "name": conflict.name,
            "available_days": conflict.available_days,
            "available_from": _iso_of_none(conflict.available_from),
            "conflicts": conflict.conflicts,
        }
        for conflict in result.product_conflicts
    ]
    return {
        "product_blocks": product_blocks,
        "cart_products": cart_products,
        "cart_conflict": result.cart_conflict,
    }


@ratelimit(key="ip", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def available_dates(request: Request) -> Response:
    """Return available pickup dates based on tenant cutoff_time and optional location filter."""
    tenant = request.tenant
    account, price_category = _resolve_account_and_category(request, tenant)
    cutoff = get_effective_cutoff(tenant, price_category, account)
    location_param = request.query_params.get("location")
    location = _resolve_location(location_param, tenant)
    dates, blocked, _full, extra = _pickup_dates_and_blocked(
        tenant, location_param, location, cutoff
    )
    # Filter de groene dagen op de mandje-producten (#19) als die zijn meegegeven.
    cart_products, requested_date = _resolve_cart_query(request, tenant)
    availability: ProductDateAvailability | None = None
    if cart_products:
        availability = product_availability_for_dates(
            products=cart_products,
            candidate_dates=dates,
            cutoff_time=cutoff.cutoff_time,
            order_cutoff_days=cutoff.order_cutoff_days,
            now=timezone.localtime(),
        )
        dates = availability.available_dates
    available = _date_items(dates, extra)
    # Opt-in object-vorm met gesloten dagen (voor de datumpickers die ze rood tonen).
    # Een meegegeven mandje (products) dwingt ook de object-vorm af. Zonder beide
    # blijft de respons een platte lijst (backward compatible).
    regels = _resolve_mandje_regels(request)
    if request.query_params.get("with_closed") or availability is not None or regels:
        closed = [
            {"date": d.isoformat(), "reason": reason} for d, reason in sorted(blocked.items())
        ]
        body: dict[str, object] = {
            "available_dates": available,
            "closed_dates": closed,
            "extra_open_dates": _extra_open_dates(extra, dates),
        }
        if availability is not None:
            body.update(_availability_fields(availability))
        # Cap-restant per mandje-product voor de gevraagde datum. Additief: zonder
        # ?date blijft de respons exact zoals hij was.
        body.update(
            _cart_capacity_fields(cart_products, requested_date, tenant, eigen_holder(request))
        )
        body.update(_vol_voor_mandje_fields(regels, dates, tenant, account, requested_date))
        return Response(body)
    return Response(available)


def _cart_is_boeking(products: list[Product]) -> bool:
    """Boekmodus van de afrekenpagina: het mandje bestaat alleen uit boekingen.

    Alleen weergave, geen extra query (de mandje-producten zijn al geladen met hun
    parent). Leeg mandje of iets anders erbij = gewone modus.
    """
    return bool(products) and all(p.boeking_effectief for p in products)


def _apply_volle_boekingsdagen(
    products: list[Product], dates: list[date], blocked: dict[date, str], tenant: Tenant
) -> tuple[list[date], set[date]]:
    """Boekmodus: haal de volle dagen van de boeking uit de groene lijst.

    Zelfde vorm als ``_apply_full_dates``: muteert ``blocked`` (reden
    "Volgeboekt") en geeft de overgebleven datums plus de volle set terug. Alleen
    voor een mandje met uitsluitend boekingen; een gewoon of gemengd mandje kost
    hier nul queries (de cap-check volgt daar pas na het kiezen van de dag).
    """
    if not _cart_is_boeking(products):
        return dates, set()
    full = volle_boekingsdagen(products, dates, tenant)
    if not full:
        return dates, set()
    blocked.update(dict.fromkeys(full, "Volgeboekt"))
    return [d for d in dates if d not in full], full


def _closed_dates(blocked: dict[date, str], full: set[date]) -> list[dict[str, object]]:
    """``closed_dates`` = ALLE geblokkeerde datums voor de locatie (ook stille sluitingen).

    Een volle dag (tijdsblok of boeking) krijgt het expliciete veld ``"vol": true``,
    zodat de kalender niet op de reden-tekst hoeft te matchen. Andere dagen houden
    exact de oude vorm.
    """
    closed: list[dict[str, object]] = []
    for d, reason in sorted(blocked.items()):
        entry: dict[str, object] = {"date": d.isoformat(), "reason": reason}
        if d in full:
            entry["vol"] = True
        closed.append(entry)
    return closed


@ratelimit(key="ip", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def checkout_config(request: Request) -> Response:
    """
    Return checkout configuration: shipping fee, VAT rates, and available dates.

    Response format:
    {
        "shipping_fee": {"price": "6.95", "vat_rate": "21.00"},
        "kleine_bestelling": {"grens": 15, "bedrag": "5.00", "vat_rate": "9.00"} of null,
        "vat_rates": {"low": "9.00", "high": "21.00"},
        "available_dates": [{"date": "2026-02-09", "day": "Sunday"}, ...]
    }
    """
    tenant = request.tenant

    # Resolve account and price category for cascade
    account, price_category = _resolve_account_and_category(request, tenant)

    # Verzendprijs op dezelfde basis als de productprijzen (incl btw waar de
    # categorie incl toont), zodat het schermtotaal gelijk is aan de server.
    shipping_fee_data: dict[str, str] | None = None
    shipping_fee = shipping_fee_for_display(tenant, price_category, account)
    if shipping_fee is not None:
        shipping_fee_data = {
            "price": str(shipping_fee.price),
            # Van decimaal (0.21) naar procent-string ("21.00").
            "vat_rate": f"{shipping_fee.vat_rate * 100:.2f}",
        }

    # Get VAT rates
    # Return all VAT rates keyed by slug (e.g. {"laag": "9.00", "hoog": "21.00", "vrijgesteld": "0.00"})
    # Frontend uses product.vat_slug to look up the correct rate per cart item
    vat_rates: dict[str, str] = {}
    for vat_cat in VatCategory.objects.for_tenant(tenant):
        vat_rates[vat_cat.slug] = f"{vat_cat.rate * 100:.2f}"

    # Get available dates (with optional location filtering) + gesloten dagen.
    cutoff = get_effective_cutoff(tenant, price_category, account)
    location_param = request.query_params.get("location")
    location = _resolve_location(location_param, tenant)
    dates, blocked, full, extra = _pickup_dates_and_blocked(
        tenant, location_param, location, cutoff
    )
    # Filter de groene dagen op de mandje-producten (#19) als die zijn meegegeven.
    cart_products, requested_date = _resolve_cart_query(request, tenant)
    availability: ProductDateAvailability | None = None
    if cart_products:
        availability = product_availability_for_dates(
            products=cart_products,
            candidate_dates=dates,
            cutoff_time=cutoff.cutoff_time,
            order_cutoff_days=cutoff.order_cutoff_days,
            now=timezone.localtime(),
        )
        dates = availability.available_dates
    # Na het weekdag- en besteltijdfilter: hooguit een handvol kandidaat-dagen.
    dates, volle_boeking = _apply_volle_boekingsdagen(cart_products, dates, blocked, tenant)
    available_dates_list = _date_items(dates, extra)
    closed_dates_list = _closed_dates(blocked, full | volle_boeking)

    # Thresholds via cascade: account -> category -> tenant
    thresholds = get_effective_thresholds(
        tenant=tenant,
        price_category=price_category,
        account=account,
    )

    free_shipping_threshold = None
    if thresholds.free_shipping_threshold is not None:
        free_shipping_threshold = str(thresholds.free_shipping_threshold)

    minimum_order_amount = None
    if thresholds.minimum_order_amount is not None and thresholds.minimum_order_amount > Decimal(
        "0.00"
    ):
        minimum_order_amount = str(thresholds.minimum_order_amount)

    # Vacation message (for JS consumers): reden van een vandaag-actieve sluiting.
    today_reason = blocked.get(timezone.localdate(), "")
    vacation_message = today_reason if today_reason and today_reason != "Gesloten" else ""

    # Payment methods via cascade (include location exclusions)
    if price_category:
        payment_methods = get_effective_payment_methods(
            tenant,
            price_category,
            customer_account=account,
            pickup_location=location,
        )
    else:
        payment_methods = ["mollie"]

    # Werkwoordvorm zoals de buren ("Online betalen", "Afrekenen bij afhalen"):
    # een kaal "Bitcoin" las als een merk tussen twee handelingen. In de paginataal (49T014).
    payment_labels = {
        "mollie": gettext("Online betalen"),
        "on_account": gettext("Op rekening"),
        "cod": gettext("Afrekenen bij afhalen"),
        "bitcoin": gettext("Betalen met Bitcoin"),
    }

    response_body: dict[str, object] = {
        "shipping_fee": shipping_fee_data,
        "free_shipping_threshold": free_shipping_threshold,
        "minimum_order_amount": minimum_order_amount,
        "kleine_bestelling": toeslag_voor_weergave(tenant, account, price_category),
        "fulfilment_mode": _modus_met_deur(request, tenant, price_category, account),
        "vat_rates": vat_rates,
        "available_dates": available_dates_list,
        "closed_dates": closed_dates_list,
        "extra_open_dates": _extra_open_dates(extra, dates),
        "vacation_message": vacation_message,
        "allowed_payment_methods": payment_methods,
        "payment_method_labels": {m: payment_labels.get(m, m) for m in payment_methods},
        "cutoff_time": str(cutoff.cutoff_time) if cutoff.cutoff_time else None,
        "order_cutoff_days": cutoff.order_cutoff_days,
    }
    # Mandje-producten meegegeven (#19): voeg de gestructureerde blokkades toe.
    # Zonder products-param blijft de respons exact gelijk (backward compatible).
    if availability is not None:
        response_body.update(_availability_fields(availability))
    response_body.update(verzend_config(tenant, price_category, account, cart_products or []))
    response_body.update(
        _cart_capacity_fields(cart_products, requested_date, tenant, eigen_holder(request))
    )
    response_body.update(
        _vol_voor_mandje_fields(
            _resolve_mandje_regels(request), dates, tenant, account, requested_date
        )
    )
    response_body["cart_is_boeking"] = _cart_is_boeking(cart_products)
    # Keuze 1 of 2 personen (docs/features/boeking-product.md); gewoon mandje: geen werk.
    response_body["boeking_keuzes"] = (
        boeking_keuzes(tenant=tenant, products=cart_products, account=account)
        if response_body["cart_is_boeking"]
        else []
    )
    return Response(response_body)


def _modus_met_deur(request: Any, tenant: Any, price_category: Any, account: Any) -> str:
    """Afhandeling volgens de gekozen deur (shop/services/deur.py), anders de cascade."""
    from shop.services.deur import effectieve_modus

    modus = get_effective_fulfilment_mode(tenant, price_category, account)
    return effectieve_modus(request, tenant, price_category, account, modus)
