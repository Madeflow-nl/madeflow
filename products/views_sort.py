"""Sort-endpoints voor de backoffice (webshop-volgorde per categorie).

Verhuisd uit ``products/views.py`` (COMMIT_2) zonder gedragswijziging: zelfde
URL-namen, zelfde response-vorm, zelfde auth. De per-categorie sort-service
schrijft (tot COMMIT_3) nog naar ``Product.webshop_order``.
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from core.mixins import role_required
from core.models import TenantStaff
from pricing.utils import price_excl_to_incl, quantize_for_display
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductCategoryOrder,
    ProductPrice,
)
from products.serializers import CategoryAllesReorderSerializer, ProductReorderSerializer
from products.services import (
    CategoryReorderError,
    ProductReorderError,
    reorder_categories_with_alles,
    reorder_products_global,
    reorder_products_in_category,
)


def _parse_json(request: HttpRequest) -> tuple[dict[str, Any] | None, JsonResponse | None]:
    """Parse JSON body. Geeft (data, None) of (None, 400-response)."""
    try:
        return json.loads(request.body), None
    except (json.JSONDecodeError, ValueError):
        return None, JsonResponse({"error": _("Ongeldige JSON.")}, status=400)


def _first_error(errors: dict[str, Any]) -> str:
    """Eerste validatiefout uit serializer.errors als platte string voor de UI."""
    first = next(iter(errors.values()), "Validatiefout.")
    return str(first[0]) if isinstance(first, list) and first else str(first)


def _panel_price(excl: Any, vat_category: Any, display_incl_vat: bool) -> str:
    """Display-prijs voor het paneel: incl of excl BTW volgens de categorie-instelling.

    Spiegelt wat de webshop toont (PriceCategory.display_incl_vat), zodat de
    bakker in het paneel hetzelfde bedrag ziet als de klant.
    """
    if display_incl_vat and vat_category is not None:
        return str(price_excl_to_incl(excl, vat_category.rate))
    return str(quantize_for_display(excl))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def category_products_api(request: HttpRequest, category_id: int) -> JsonResponse:
    """Actieve, niet-gearchiveerde top-level producten van een categorie in webshop_order (plat, price-map, geen ProductListView-N+1)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    category = get_object_or_404(ProductCategory.objects.for_tenant(tenant), pk=category_id)
    products = list(
        Product.objects.for_tenant(tenant)
        .filter(is_active=True, is_archived=False, parent__isnull=True, categories=category)
        .select_related("vat_category")
    )

    # Per-categorie volgorde uit ProductCategoryOrder (1 query); producten zonder
    # rij vallen terug op Product.webshop_order (lazy, COMMIT_3).
    order_map: dict[int, int] = dict(
        ProductCategoryOrder.objects.for_tenant(tenant)
        .filter(category=category, product_id__in=[p.pk for p in products])
        .values_list("product_id", "order")
    )
    products.sort(key=lambda p: (order_map.get(p.pk, p.webshop_order), p.name))

    default_category = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    display_incl_vat = bool(default_category and default_category.display_incl_vat)
    price_map: dict[int, Any] = {}
    if default_category is not None and products:
        price_map = dict(
            ProductPrice.objects.filter(
                product_id__in=[p.pk for p in products], category=default_category
            ).values_list("product_id", "price")
        )

    data = [
        {
            "id": p.pk,
            "name": p.name,
            "thumbnail": p.image_small_url,
            "price": (
                _panel_price(price_map[p.pk], p.vat_category, display_incl_vat)
                if p.pk in price_map
                else None
            ),
        }
        for p in products
    ]
    return JsonResponse(data, safe=False)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_POST
def category_products_reorder_api(request: HttpRequest, category_id: int) -> JsonResponse:
    """Sla de nieuwe volgorde op (``{"ids": [3, 1, 2]}``); buitendeur-check tenant+categorie, service her-valideert fail-closed (ADR-0002 regel 2)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    category = get_object_or_404(ProductCategory.objects.for_tenant(tenant), pk=category_id)
    data, err = _parse_json(request)
    if err is not None:
        return err

    serializer = ProductReorderSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    ids: list[int] = serializer.validated_data["ids"]

    owned_ids = set(
        Product.objects.for_tenant(tenant)
        .filter(pk__in=ids, categories=category, parent__isnull=True)
        .values_list("pk", flat=True)
    )
    if set(ids) != owned_ids:
        return JsonResponse(
            {"error": _("Een of meer product-IDs horen niet bij deze categorie.")},
            status=400,
        )

    try:
        reorder_products_in_category(tenant, category, ids)
    except ProductReorderError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse({"ok": True})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def products_webshop_order_api(request: HttpRequest) -> JsonResponse:
    """Alle webshop-zichtbare top-level producten in webshop_order (Alles-paneel).

    Zelfde set als de webshop-Alles-pagina (actief, niet-gearchiveerd, geen
    verzendkosten, top-level). Lichtgewicht output met price-map (geen N+1) en de
    eerste categorie als hint.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    products = list(
        Product.objects.for_tenant(tenant)
        .filter(is_active=True, is_archived=False, parent__isnull=True, is_shipping_fee=False)
        .select_related("vat_category")
        .prefetch_related("categories")
        .order_by("webshop_order", "name")
    )

    default_category = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    display_incl_vat = bool(default_category and default_category.display_incl_vat)
    price_map: dict[int, Any] = {}
    if default_category is not None and products:
        price_map = dict(
            ProductPrice.objects.filter(
                product_id__in=[p.pk for p in products], category=default_category
            ).values_list("product_id", "price")
        )

    data = []
    for p in products:
        cats = list(p.categories.all())
        data.append(
            {
                "id": p.pk,
                "name": p.name,
                "thumbnail": p.image_small_url,
                "price": (
                    _panel_price(price_map[p.pk], p.vat_category, display_incl_vat)
                    if p.pk in price_map
                    else None
                ),
                "category_label": cats[0].name if cats else "",
            }
        )
    return JsonResponse(data, safe=False)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_POST
def products_webshop_order_reorder_api(request: HttpRequest) -> JsonResponse:
    """Sla de Alles-volgorde op (``{"ids": [...]}``); buitendeur-check tenant + webshop-zichtbaar, service her-valideert fail-closed (ADR-0002 regel 2)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    data, err = _parse_json(request)
    if err is not None:
        return err

    serializer = ProductReorderSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    ids: list[int] = serializer.validated_data["ids"]

    owned_ids = set(
        Product.objects.for_tenant(tenant)
        .filter(
            pk__in=ids,
            is_active=True,
            is_archived=False,
            parent__isnull=True,
            is_shipping_fee=False,
        )
        .values_list("pk", flat=True)
    )
    if set(ids) != owned_ids:
        return JsonResponse(
            {
                "error": _(
                    "Een of meer product-IDs horen niet bij deze bakkerij of zijn niet webshop-zichtbaar."
                )
            },
            status=400,
        )

    try:
        reorder_products_global(tenant, ids)
    except ProductReorderError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse({"ok": True})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_POST
def category_reorder_api(request: HttpRequest) -> JsonResponse:
    """Sla de categorie-tab-volgorde op incl. de Alles-tab-positie (``{"order": [3, "all", 1]}``).

    Buitendeur: de serializer valideert structuur + eigen-tenant-ownership (tenant
    via context); de service her-valideert fail-closed vóór de write (ADR-0002
    regel 2). Het ``"all"``-token markeert de positie van de Alles-tab op dezelfde
    schaal als de categorie-``display_order``.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    data, err = _parse_json(request)
    if err is not None:
        return err

    serializer = CategoryAllesReorderSerializer(data=data, context={"tenant": tenant})
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    try:
        reorder_categories_with_alles(tenant, serializer.validated_data["order"])
    except CategoryReorderError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse({"ok": True})
