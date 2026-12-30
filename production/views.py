"""
Production views - matrix, dag-API, PDF endpoints.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from orders.models import Order
from production.dataclasses import DayQuantities
from production.forms import VoorraadCorrectieForm
from production.forms_matrix import MatrixPeriodForm
from production.services import (
    boek_voorraad_correctie,
    bulk_dag_projectie,
    bulk_nu_stand,
    get_production_context,
)
from production.services._production import eigen_punten_namen
from production.services.extra_opslaan import zet_extra
from production.services.matrix_context import (
    build_matrix_day_columns,
    build_matrix_ingredient_totals,
    build_matrix_json_data,
    load_extra_matrix_products,
    load_matrix_context,
    load_matrix_custom_texts,
    load_matrix_recipe_links,
    prepare_matrix_display,
)
from production.services.ruimte import ruimte_uitleg
from production.services.versiewissels import versiewissel_zinnen
from production.types import DagCategorieDict, DagProductDict, DagPuntDict, DagResponseDict
from products.models import DailyCapacityOverride, PeriodCapacityLimit, Product, ProductCategory
from products.services.availability import get_bulk_availability
from products.services.capacity_override import set_daily_capacity_override

logger = get_logger(__name__)

if TYPE_CHECKING:
    from core.models import Tenant


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_http_methods(["POST"])
def save_stock_production(request: HttpRequest) -> JsonResponse:
    """Save or update a StockProduction entry via AJAX."""
    try:
        data = json.loads(request.body)
        product_id = int(data["product_id"])
        production_date = date.fromisoformat(data["production_date"])
        quantity = int(data.get("quantity", 0))
        note = data.get("note", "")
    except (json.JSONDecodeError, KeyError, ValueError):
        logger.warning("stock_production_invalid_input", exc_info=True)
        return JsonResponse({"error": "Ongeldige invoer."}, status=400)

    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        aangemaakt = zet_extra(
            tenant,
            production_date,
            {product_id: quantity},
            request.user,
            request=request,
            notitie=note,
        )
    except ValueError:
        return JsonResponse({"error": "Onbekend product."}, status=400)
    if quantity <= 0:
        return JsonResponse({"success": True, "deleted": True})
    return JsonResponse(
        {"success": True, "created": product_id in aangemaakt, "quantity": quantity}
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_http_methods(["POST"])
def save_voorraad_correctie(request: HttpRequest) -> JsonResponse:
    """Boek een voorraad-correctie via de Form (business-logica in twee lagen)."""
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Ongeldige invoer."}, status=400)

    tenant = request.tenant  # type: ignore[attr-defined]
    form = VoorraadCorrectieForm(data, tenant=tenant)
    if not form.is_valid():
        return JsonResponse({"error": "Ongeldige invoer.", "errors": form.errors}, status=400)

    d = form.cleaned_data
    try:
        correctie = boek_voorraad_correctie(
            tenant=tenant,
            product=d["product"],
            correction_date=d["correction_date"],
            gecorrigeerde_stand=d["gecorrigeerde_stand"],
            actor=request.user,
            note=d["note"],
            request=request,
        )
    except ValidationError as e:
        return JsonResponse({"error": "; ".join(e.messages)}, status=400)

    return JsonResponse(
        {
            "success": True,
            "geschatte_stand": correctie.geschatte_stand,
            "gecorrigeerde_stand": correctie.gecorrigeerde_stand,
            "verschil": correctie.verschil,
            "richting": correctie.richting,
        }
    )


def _parse_date_range(request: HttpRequest) -> tuple[str, date, date]:
    """Parse period/date range from query params. Shared by PDF views."""
    today = timezone.localdate()
    period = request.GET.get("period", "week")

    if period == "today":
        date_from = today
        date_to = today
    elif period == "tomorrow":
        date_from = today + timedelta(days=1)
        date_to = date_from
    elif period == "custom":
        try:
            date_from = date.fromisoformat(request.GET["start_date"])
            date_to = date.fromisoformat(request.GET["end_date"])
        except (KeyError, ValueError):
            period = "today"
            date_from = today
            date_to = today
        else:
            if date_from > date_to:
                date_from, date_to = date_to, date_from
    else:
        period = "week"
        date_from = today - timedelta(days=today.weekday())
        date_to = date_from + timedelta(days=6)

    return period, date_from, date_to


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
def bereidingsoverzicht_pdf(request: HttpRequest) -> HttpResponse:
    """Genereer bereidingsoverzicht PDF (dagkaart + proceskaart) voor een datumrange."""
    from production.pdfs.bereiding_v2 import generate_bereidingsoverzicht_pdf

    _period, date_from, date_to = _parse_date_range(request)

    tenant = request.tenant  # type: ignore[attr-defined]
    production_ctx = get_production_context(tenant, date_from, date_to)
    pdf_bytes = generate_bereidingsoverzicht_pdf(
        production_ctx, tenant, date_from=date_from, date_to=date_to
    )

    if date_from == date_to:
        filename = f"bereidingsoverzicht-{date_from.isoformat()}.pdf"
    else:
        filename = f"bereidingsoverzicht-{date_from.isoformat()}-{date_to.isoformat()}.pdf"
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
def productielijst_pdf(request: HttpRequest) -> HttpResponse:
    """Productielijst PDF: aantallen per product, per dag een eigen kolom."""
    from production.pdfs.productielijst_pdf import generate_productielijst_pdf

    _period, date_from, date_to = _parse_date_range(request)

    tenant = request.tenant  # type: ignore[attr-defined]
    production_ctx = get_production_context(tenant, date_from, date_to)
    pdf_bytes = generate_productielijst_pdf(production_ctx, tenant)

    if date_from == date_to:
        filename = f"productielijst-{date_from.isoformat()}.pdf"
    else:
        filename = f"productielijst-{date_from.isoformat()}-{date_to.isoformat()}.pdf"
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
def bestellingenoverzicht_pdf(request: HttpRequest) -> HttpResponse:
    """Generate bestellingenoverzicht PDF — alle orders per klant × product."""
    from production.pdfs.order_matrix import (
        build_order_matrix_data,
        build_order_matrix_pdf_response,
    )

    _period, date_from, date_to = _parse_date_range(request)

    tenant = request.tenant  # type: ignore[attr-defined]
    orders = (
        Order.objects.filter(
            tenant=tenant,
            pickup_date__gte=date_from,
            pickup_date__lte=date_to,
            status__in=["pending", "processing", "ready_pickup", "ready_shipping"],
        )
        # Split parents zijn dood voor business logic — alleen audit trail.
        # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
        .exclude(is_split_parent=True)
        .select_related("customer", "pickup_location")
        .prefetch_related("lines__product")
    )

    matrix_data = build_order_matrix_data(orders)
    return build_order_matrix_pdf_response(matrix_data, date_from, date_to, tenant=tenant)


def _verrijk_met_voorraad(
    production_ctx: object, tenant: Tenant, today: date, days: list[date]
) -> tuple[bool, dict[int, int]]:
    """Hang de voorraad-nu-stand + per-dag-projectie op elk product-dataobject.

    Alleen als de tenant voorraad aan heeft. Bulk (geen N+1): één nu-stand-snapshot
    plus één projectie-bulk. De cellen worden per dag voor-geflatten zodat de
    uitklap-sub-rij ze in de day-loop kan tonen. Geeft ``(voorraad_actief, standen)``
    terug: de bool voor de template-guard, de standen-dict voor de reactieve chip-seed.
    """
    voorraad_actief = bool(getattr(tenant, "voorraad_actief", False))
    if not voorraad_actief:
        return False, {}

    standen = bulk_nu_stand(tenant, today)
    projectie = bulk_dag_projectie(tenant, days, today)
    for cat in production_ctx.categories:  # type: ignore[attr-defined]
        for product in cat.products:
            product.voorraad_stand = standen.get(product.product_id)
            cellen = [projectie.get(product.product_id, {}).get(d) for d in days]
            product.projectie_cells = cellen
            product.week_tekort = any(c is not None and c.tekort for c in cellen)
    return True, standen


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
def production_matrix(request: HttpRequest) -> HttpResponse:
    """Multi-day production matrix view (read-only)."""
    today = timezone.localdate()
    parameters = MatrixPeriodForm(request.GET, today=today)
    parameters.is_valid()  # Historische fallbacks per veld, zonder nieuwe foutpagina.
    period = parameters.cleaned_data["period"]
    date_from = parameters.cleaned_data["date_from"]
    date_to = parameters.cleaned_data["date_to"]

    tenant = request.tenant  # type: ignore[attr-defined]
    production_ctx = load_matrix_context(tenant=tenant, date_from=date_from, date_to=date_to)

    prepare_matrix_display(production_ctx)
    days = production_ctx.days

    # Voorraad-chip + per-dag-verloop (maak-artikel): apart gehouden zodat de
    # matrix-view niet verder in complexiteit groeit.
    voorraad_actief, voorraad_standen_js = _verrijk_met_voorraad(
        production_ctx, tenant, today, days
    )

    ingredient_totals_display = build_matrix_ingredient_totals(production_ctx)

    has_data = bool(production_ctx.categories)
    col_count = len(days) * 3 + 5

    all_active_products = load_extra_matrix_products(production_ctx, tenant=tenant)

    context: dict[str, object] = {
        "period": period,
        "date_from": date_from,
        "date_to": date_to,
        "today": today,
        "production_ctx": production_ctx,
        "has_data": has_data,
        "col_count": col_count,
        "all_active_products": all_active_products,
        "ingredient_totals_display": ingredient_totals_display,
        "voorraad_actief": voorraad_actief,
        "versiewissels": versiewissel_zinnen(production_ctx.versiewissels),
        # Kolom eigen verkooppunten in het dagpaneel: één naam, "Punten", of geen.
        "eigen_punten": eigen_punten_namen(tenant, production_ctx),
    }

    days_columns = build_matrix_day_columns(production_ctx)
    matrix_json_data = build_matrix_json_data(
        production_ctx,
        period=period,
        date_from=date_from,
        date_to=date_to,
        selected_day=parameters.cleaned_data["selected_day"],
        stock_levels=voorraad_standen_js,
    )

    recipe_urls, recipe_names = load_matrix_recipe_links(production_ctx, tenant=tenant)

    context["days_columns"] = days_columns
    context["num_days"] = len(days)
    context["matrix_data"] = matrix_json_data
    context["recipe_urls_data"] = recipe_urls
    context["recipe_names_data"] = recipe_names

    context["custom_text_lines_by_day"] = load_matrix_custom_texts(
        tenant=tenant, date_from=date_from, date_to=date_to
    )

    # De oude matrix (?legacy=1) is weg sinds R9e: hij riep functies aan die niet meer bestonden.
    return render(request, "production/matrix_v2.html", context)


# ---------------------------------------------------------------------------
# Dag-API endpoint (GET + POST)
# ---------------------------------------------------------------------------


def _pickup_date_for(tenant: Tenant, production_date: date) -> date:
    """De ophaaldag die bij een bakdag hoort: production_date + production_lead_days.

    De cap/override leeft op de ophaaldag (zo telt de webshop), terwijl het bakken
    op production_date gebeurt. Bij lead 0 vallen beide samen (ongewijzigd gedrag).
    """
    return production_date + timedelta(days=tenant.production_lead_days)


def _day_over_plan(
    override: int | None,
    weekly: int | None,
    period_caps: Iterable[int],
) -> bool:
    """True als de dag-instelling boven een planningslaag uitkomt.

    Alleen zinvol als er een dag-instelling (*override*) staat: die wint van
    week en periode, dus de vraag is of de bakker met dat getal bewust boven zijn
    plan gaat zitten. Geen override -> de planning geldt gewoon, nooit "boven
    plan". Vergelijkt de override-waarde met de caps, niet met bestellingen: het
    icoontje zegt "je hebt deze dag hoger gezet dan je plan toestaat", los van
    hoeveel er al verkocht is (die nuance staat in de modal-melding).
    """
    if override is None:
        return False
    if weekly is not None and override > weekly:
        return True
    return any(override > cap for cap in period_caps)


def _punten(dq: DayQuantities) -> list[DagPuntDict]:
    """Interne aantallen per eigen verkooppunt, voor de dag-API."""
    return [DagPuntDict(naam=punt.naam, aantal=punt.aantal) for punt in dq.intern_per_punt]


def _build_dag_response(tenant: Tenant, production_date: date) -> DagResponseDict:
    """Build a DagResponseDict for a single production date."""
    ctx = get_production_context(tenant, production_date, production_date)
    pickup_date = _pickup_date_for(tenant, production_date)

    # Lookup category PK by name (one query, cached for this request)
    cat_id_by_name: dict[str, int] = dict(
        ProductCategory.objects.filter(tenant=tenant).values_list("name", "id")
    )

    # Collect all product IDs for bulk availability
    all_pids: list[int] = []
    for cat in ctx.categories:
        for p in cat.products:
            all_pids.append(p.product_id)

    # Cap + availability leven op de OPHAALDAG (production_date + lead), niet op de
    # bakdag, zodat ze kloppen met wat de webshop op die ophaaldag telt.
    avail_map = get_bulk_availability(all_pids, pickup_date, tenant) if all_pids else {}

    # Overrides leven op de capacity_root (parent bij varianten): resolve de
    # root-ids en check het override-bestaan daar, niet op de getoonde pids.
    root_id_by_pid: dict[int, int] = {
        pk: parent_id or pk
        for pk, parent_id in Product.objects.filter(pk__in=all_pids, tenant=tenant).values_list(
            "pk", "parent_id"
        )
    }
    root_ids = set(root_id_by_pid.values())
    # Override-WAARDEN per root (0 is een aantal, dus dict, geen set).
    override_caps: dict[int, int] = dict(
        DailyCapacityOverride.objects.filter(
            product_id__in=root_ids, date=pickup_date, tenant=tenant
        ).values_list("product_id", "capacity")
    )
    # Vaste daglimiet + weeklimiet per root, voor de dag-laag zonder override en
    # voor de "boven het plan"-check.
    root_caps: dict[int, tuple[int | None, int | None]] = {
        pk: (daily, weekly)
        for pk, daily, weekly in Product.objects.filter(pk__in=root_ids, tenant=tenant).values_list(
            "pk", "daily_capacity", "weekly_capacity"
        )
    }
    root_daily: dict[int, int | None] = {pk: caps[0] for pk, caps in root_caps.items()}
    # Periodelimieten die de ophaaldag dekken, per root (1 query voor de hele lijst).
    period_caps_per_root: dict[int, list[int]] = {}
    for rpk, cap in PeriodCapacityLimit.objects.filter(
        product_id__in=root_ids,
        start_date__lte=pickup_date,
        end_date__gte=pickup_date,
        tenant=tenant,
    ).values_list("product_id", "capacity"):
        period_caps_per_root.setdefault(rpk, []).append(cap)

    categories: list[DagCategorieDict] = []
    for cat in ctx.categories:
        products: list[DagProductDict] = []
        for p in cat.products:
            dq = p.per_day[production_date]
            info = avail_map.get(p.product_id)
            root_id = root_id_by_pid.get(p.product_id)
            has_override = root_id in override_caps
            if info is not None:
                cap_source = "override" if has_override else "default"
            else:
                cap_source = None
            # De echte dag-laag: override wint van de vaste daglimiet.
            if root_id is None:
                day_capacity: int | None = None
            elif has_override:
                day_capacity = override_caps[root_id]
            else:
                day_capacity = root_daily.get(root_id)
            if root_id is not None:
                override_val = override_caps[root_id] if has_override else None
                weekly = root_caps.get(root_id, (None, None))[1]
                period_caps = period_caps_per_root.get(root_id, ())
            else:
                override_val, weekly, period_caps = None, None, ()
            over_plan = _day_over_plan(override_val, weekly, period_caps)
            boven_limiet, uitleg = ruimte_uitleg(info)
            products.append(
                DagProductDict(
                    product_id=p.product_id,
                    name=p.product_name,
                    besteld=dq.klant_qty,
                    extra=dq.stock_qty,
                    intern=dq.intern_qty,
                    punten=_punten(dq),
                    totaal=dq.total,
                    buiten_deeg=dq.buiten_deeg,
                    capacity=info.capacity if info else None,
                    capacity_source=cap_source,
                    available=info.available if info else None,
                    day_capacity=day_capacity,
                    binding_layer=info.binding_kind if info else None,
                    over_plan=over_plan,
                    boven_limiet=boven_limiet,
                    ruimte_uitleg=uitleg,
                )
            )
        categories.append(
            DagCategorieDict(
                categorie_id=cat_id_by_name.get(cat.name, 0),
                name=cat.name,
                products=products,
            )
        )

    return DagResponseDict(
        date=production_date.isoformat(),
        categories=categories,
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_http_methods(["GET", "POST"])
def dag_api_view(request: HttpRequest, date_str: str) -> JsonResponse:
    """REST endpoint for single-day production data.

    GET  — return categories with product quantities for the given date.
    POST — upsert extra (stock) production quantities, return updated data.
    """
    # Strict date validation (YYYY-MM-DD only)
    try:
        production_date = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return JsonResponse({"error": f"Ongeldig datumformaat: {date_str}"}, status=400)

    tenant = request.tenant  # type: ignore[attr-defined]

    if request.method == "POST":
        try:
            body = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Ongeldige JSON body"}, status=400)

        products: list[dict[str, int]] = body.get("products", [])
        aantallen = {int(item["product_id"]): int(item.get("quantity", 0)) for item in products}
        try:
            zet_extra(tenant, production_date, aantallen, request.user, request=request)
        except ValueError:
            return JsonResponse({"error": "Onbekend product."}, status=400)

        # Process capacity overrides. De override (= webshop-cap) hoort op de
        # OPHAALDAG; StockProduction hierboven blijft op de bakdag. Schrijven
        # loopt via de gedeelde service (single source, incl. activity-log).
        pickup_date = _pickup_date_for(tenant, production_date)
        capacity_overrides: list[dict[str, Any]] = body.get("capacity_overrides", [])
        for co in capacity_overrides:
            co_product_id: int = int(co["product_id"])
            co_capacity: int | None = co.get("capacity")
            prod = (
                Product.objects.filter(pk=co_product_id, tenant=tenant)
                .select_related("parent")
                .first()
            )
            if prod is None:
                continue
            set_daily_capacity_override(
                prod,
                pickup_date,
                None if co_capacity is None else int(co_capacity),
                tenant,
                request.user,
                request=request,
            )

    return JsonResponse(_build_dag_response(tenant, production_date))
