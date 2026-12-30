"""Product-picker API view (R5a).

GET /orders/api/picker-products/?search=&page=&page_size=&order_id=

Gedeelde endpoint die rijke product-shape met paginering levert. Bedoeld
voor zowel order-create (POS) als order-detail "+ Product"-modal (R5b/c
maken de UI-callers).

- Permissie: TenantStaff role CASHIER of hoger (level 10+). De kassa-POS
  (kassa.<tenant>, cashier-niveau) hergebruikt dit endpoint voor de
  productlijst; een cashier mag productdata + prijzen lezen.
- Tenant-scoped via `request.tenant` middleware.
- Input validatie via `PickerQuerySerializer` (DRF Serializer, ADR-0002).
- Output handmatig gebouwd in `picker_query` service.

Function-based view consistent met `pos_api.pos_products` en
`order_api.api_products`. De Serializer wordt geïnstantieerd binnen
de view; geen DRF APIView nodig.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from core.mixins import role_required
from core.models import TenantStaff
from orders.serializers_picker import PickerQuerySerializer
from orders.services.picker_query import get_picker_products_page
from products.models import ProductCategory

if TYPE_CHECKING:
    from core.models import Tenant


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def picker_products(request: HttpRequest) -> JsonResponse:
    """GET-only endpoint voor de product-picker."""
    tenant: Tenant = request.tenant  # type: ignore[attr-defined]

    query_serializer = PickerQuerySerializer(data=request.GET)
    try:
        query_serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    params = query_serializer.validated_data

    payload = get_picker_products_page(
        tenant=tenant,
        search=params["search"],
        page=params["page"],
        page_size=params["page_size"],
        order_id=params["order_id"],
        price_category_slug=params["price_category"],
    )
    return JsonResponse(payload)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def picker_categories(request: HttpRequest) -> JsonResponse:
    """Levert alle ACTIEVE categorieën, ongeacht de `show_in_pos`-vlag.

    Verschil met `/orders/api/pos-categories/`: dat endpoint filtert ook op
    `show_in_pos=True` voor de kassa-context. Voor de backoffice product-
    picker willen we de bredere lijst.
    """
    tenant: Tenant = request.tenant  # type: ignore[attr-defined]
    categories = (
        ProductCategory.objects.for_tenant(tenant)
        .filter(is_active=True)
        .order_by("display_order", "name")
    )
    payload = [{"id": c.id, "name": c.name, "slug": c.slug} for c in categories]
    return JsonResponse(payload, safe=False)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def free_line_config(request: HttpRequest) -> JsonResponse:
    """Config voor de "Diversen"-modal (vrije verkoop): de actieve presets + de
    tenant-BTW-categorieen. Eén bron voor alle picker-schermen (kassa + backoffice);
    het kassa-plafond zit hier bewust NIET (kassa-only; de modal regelt dat).
    """
    tenant: Tenant = request.tenant  # type: ignore[attr-defined]
    from orders.models import FreeLinePreset
    from products.models import VatCategory

    presets = [
        {"id": p.pk, "name": p.name, "rate": str(p.vat_category.rate)}
        for p in FreeLinePreset.objects.for_tenant(tenant).active().select_related("vat_category")
    ]
    vat_categories = [
        {"id": v.pk, "name": v.name, "rate": str(v.rate)}
        for v in VatCategory.objects.for_tenant(tenant).order_by("rate")
    ]
    return JsonResponse({"presets": presets, "vat_categories": vat_categories})
