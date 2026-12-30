"""POS API endpoints for product and category data."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch
from django.http import HttpRequest, JsonResponse

from core.mixins import role_required
from core.models import TenantStaff
from pricing.services import resolve_option_adjustment, resolve_price
from pricing.utils import quantize_for_display
from products.models import PriceCategory, Product, ProductCategory, ProductOption
from products.services.keuzes import keuzes_voor


def _build_prices(
    product: Product, categories: list[PriceCategory], vat_rate: Decimal
) -> dict[str, dict[str, str]]:
    """Build {slug: {excl, incl}} price dict for a product across all categories."""
    prices: dict[str, dict[str, str]] = {}
    for cat in categories:
        excl = resolve_price(product, cat)
        if excl is not None:
            prices[cat.slug] = {
                "excl": str(quantize_for_display(excl)),
                "incl": str(quantize_for_display(excl * (1 + vat_rate))),
            }
    return prices


def _build_option_adjustments(
    option: ProductOption, categories: list[PriceCategory], vat_rate: Decimal
) -> dict[str, dict[str, str]]:
    """Build {slug: {excl, incl}} meerprijs-matrix per categorie via de helper.

    Net als de prijzen-matrix: één bedrag per prijscategorie zodat de kassa de
    juiste optieprijs bij de gekozen klantgroep toont. Categorieën waarvoor de
    optie onbeschikbaar is (`resolve_option_adjustment` -> None) worden weggelaten.
    """
    adjustments: dict[str, dict[str, str]] = {}
    for cat in categories:
        adj = resolve_option_adjustment(option, cat)
        if adj is not None:
            adjustments[cat.slug] = {
                "excl": str(quantize_for_display(adj)),
                "incl": str(quantize_for_display(adj * (1 + vat_rate))),
            }
    return adjustments


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
def pos_products(request: HttpRequest) -> JsonResponse:
    """Return active parent products with variants, options, and prices."""
    tenant = request.tenant  # type: ignore[attr-defined]

    active_categories = list(
        PriceCategory.objects.for_tenant(tenant).filter(is_active=True).order_by("display_order")
    )

    products = (
        Product.objects.for_tenant(tenant)
        .active()
        .parents_only()
        .prefetch_related(
            Prefetch("variants", queryset=Product.objects.for_tenant(tenant).active()),
            "variants__prices__category",
            "variants__vat_category",
            "prices__category",
            "categories",
            "vat_category",
        )
        .order_by("name")
    )

    producten = list(products)
    # Keuzes via de koppeling (ADR-0025): alle actieve keuzes, de matrix per categorie volgt.
    keuzes = keuzes_voor(producten, None)
    result: list[dict[str, object]] = []
    for product in producten:
        vat_rate = product.vat_category.rate if product.vat_category else Decimal("0")

        result.append(
            {
                "id": product.id,
                "name": product.name,
                "sku": product.sku,
                "image_url": product.image.url if product.image else None,
                "categories": [c.slug for c in product.categories.all()],
                "prices": _build_prices(product, active_categories, vat_rate),
                "variants": [
                    {
                        "id": v.id,
                        "name": v.variant_name,
                        "prices": _build_prices(
                            v,
                            active_categories,
                            v.vat_category.rate if v.vat_category else vat_rate,
                        ),
                    }
                    for v in product.variants.all()
                ],
                "options": [
                    {
                        "id": o.id,
                        "name": o.name,
                        "price_adjustments": _build_option_adjustments(
                            o, active_categories, vat_rate
                        ),
                    }
                    for o in (k.optie for lijst in keuzes[product.pk] for k in lijst.keuzes)
                ],
                "available_from": (
                    product.available_from.isoformat() if product.available_from else None
                ),
                "available_until": (
                    product.available_until.isoformat() if product.available_until else None
                ),
                "available_days": product.available_days,
            }
        )

    return JsonResponse(result, safe=False)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
def pos_categories(request: HttpRequest) -> JsonResponse:
    """Return active POS categories ordered by display_order."""
    tenant = request.tenant  # type: ignore[attr-defined]
    categories = (
        ProductCategory.objects.for_tenant(tenant)
        .filter(is_active=True, show_in_pos=True)
        .order_by("display_order", "name")
    )

    result = [{"id": c.id, "name": c.name, "slug": c.slug} for c in categories]
    return JsonResponse(result, safe=False)
