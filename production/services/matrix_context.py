"""Tenantgebonden matrixdata laden en queryvrije schermpresentatie bouwen."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import date
from typing import TYPE_CHECKING, Any

from django.urls import reverse

from orders.models import OrderLine
from production.dataclasses import DayQuantities, ProductionContext
from production.recipe_integration import enrich_context_with_recipes
from production.services._production import get_production_context
from products.models import Product
from recipes.constants import IngredientCategory

if TYPE_CHECKING:
    from core.models import Tenant


def prepare_matrix_display(ctx: ProductionContext) -> None:
    """Voeg template-lijsten toe aan dezelfde context, met gedeelde hoeveelheidobjecten."""
    warnings = {warning.product_name: warning.message for warning in ctx.warnings}
    for category in ctx.categories:
        category.day_totals_list = [category.day_totals[day] for day in ctx.days]  # type: ignore[attr-defined]
        for product in category.products:
            product.per_day_list = [product.per_day[day] for day in ctx.days]  # type: ignore[attr-defined]
            product.warning_message = warnings.get(product.product_name, "")  # type: ignore[attr-defined]
    ctx.day_totals_list = [ctx.day_totals[day] for day in ctx.days]  # type: ignore[attr-defined]


def build_matrix_ingredient_totals(
    ctx: ProductionContext,
) -> list[tuple[str, list[tuple[str, float]]]]:
    """Converteer Decimal uitsluitend in de ingrediëntweergave; brondata blijft gelijk."""
    if not ctx.recipe_data:
        return []
    labels = dict(IngredientCategory.CHOICES)
    return [
        (
            labels.get(key, key.replace("_", " ").title()),
            [(name, float(grams)) for name, grams in ingredients],
        )
        for key, ingredients in ctx.recipe_data.ingredient_totals_by_category.items()
    ]


def build_matrix_day_columns(ctx: ProductionContext) -> list[dict[str, object]]:
    """Behoud dag-, categorie- en productvolgorde en de gedeelde DayQuantities."""
    return [
        {
            "date": day,
            "day_total": ctx.day_totals[day],
            "categories": [
                {
                    "name": category.name,
                    "day_total": category.day_totals[day],
                    "products": [
                        {"product_id": product.product_id, "dq": product.per_day[day]}
                        for product in category.products
                    ],
                }
                for category in ctx.categories
            ],
        }
        for day in ctx.days
    ]


def _heeft_intern(dq: DayQuantities) -> bool:
    return bool(dq.intern_qty)


def _per_product(
    ctx: ProductionContext,
    waarde: Callable[[DayQuantities], object],
    *,
    alleen_met: Callable[[DayQuantities], bool] | None = None,
) -> dict[int, list[object]]:
    """Per product een lijst per dag; met ``alleen_met`` alleen producten waar dat ergens geldt."""
    return {
        product.product_id: [waarde(product.per_day[day]) for day in ctx.days]
        for category in ctx.categories
        for product in category.products
        if alleen_met is None or any(alleen_met(product.per_day[day]) for day in ctx.days)
    }


def build_matrix_json_data(
    ctx: ProductionContext,
    *,
    period: str,
    date_from: date,
    date_to: date,
    selected_day: str | None,
    stock_levels: dict[int, int],
) -> dict[str, object]:
    """Bouw het bestaande JavaScript-contract uit geladen data; geen eigen selectie."""
    return {
        "period": period,
        "dateFrom": date_from.isoformat(),
        "dateTo": date_to.isoformat(),
        "selectedDay": selected_day,
        "days": [day.isoformat() for day in ctx.days],
        "categories": [category.name for category in ctx.categories],
        "stockData": {
            product.product_id: [product.per_day[day].stock_qty for day in ctx.days]
            for category in ctx.categories
            for product in category.products
        },
        # Besteld door klanten, zoals de dag-API; intern en per punt los, zodat
        # het totaal besteld + winkel + intern blijft.
        "orderData": _per_product(ctx, lambda dq: dq.klant_qty),
        "internData": _per_product(ctx, lambda dq: dq.intern_qty, alleen_met=_heeft_intern),
        "puntenData": _per_product(
            ctx,
            lambda dq: [{"naam": p.naam, "aantal": p.aantal} for p in dq.intern_per_punt],
            alleen_met=_heeft_intern,
        ),
        "buitenDeegData": _per_product(
            ctx, lambda dq: dq.buiten_deeg, alleen_met=lambda dq: bool(dq.buiten_deeg)
        ),
        "catProducts": {
            category.name: [product.product_id for product in category.products]
            for category in ctx.categories
        },
        "voorraadStanden": stock_levels,
    }


def load_matrix_context(*, tenant: Tenant, date_from: date, date_to: date) -> ProductionContext:
    """Laad de tenantcontext en verrijk eenmaal met recepten; geen eigen transactie of writes."""
    ctx = get_production_context(tenant, date_from, date_to)
    return enrich_context_with_recipes(ctx, tenant)


def load_extra_matrix_products(ctx: ProductionContext, *, tenant: Tenant) -> list[tuple[int, str]]:
    """Actieve productkeuzes buiten de geladen matrix, uitsluitend binnen deze tenant."""
    present = {product.product_id for category in ctx.categories for product in category.products}
    return list(
        Product.objects.active()
        .filter(tenant=tenant)
        .exclude(id__in=present)
        .exclude(exclude_from_production=True)
        .exclude(is_shipping_fee=True)
        .prefetch_related("categories")
        .order_by("name")
        .values_list("id", "name", flat=False)
    )


def load_matrix_recipe_links(
    ctx: ProductionContext,
    *,
    tenant: Tenant,
) -> tuple[dict[int, str], dict[int, str]]:
    """Receptlinks voor v2; namen komen uit de reeds verrijkte tenantcontext."""
    product_ids = [
        product.product_id
        for category in ctx.categories
        for product in category.products
        if product.has_recipe
    ]
    ids: dict[int, int] = {}
    if product_ids:
        ids = dict(
            Product.objects.for_tenant(tenant)
            .filter(id__in=product_ids)
            .exclude(recipe__isnull=True)
            .values_list("id", "recipe_id")
        )
    urls = {pid: reverse("recipes:recipe_detail", args=[rid]) for pid, rid in ids.items()}
    names = {
        product.product_id: product.recipe_data.recipe_name
        for category in ctx.categories
        for product in category.products
        if product.has_recipe and product.recipe_data
    }
    return urls, names


def _custom_text_line_entry(line: OrderLine) -> dict[str, Any]:
    return {
        "product_name": line.product.name if line.product else "",
        "quantity": line.quantity,
        "custom_text": line.custom_text,
        "order_number": line.order.order_number or "",
        "order_id": line.order_id,
    }


def load_matrix_custom_texts(
    *,
    tenant: Tenant,
    date_from: date,
    date_to: date,
) -> list[dict[str, Any]]:
    """Persoonlijke teksten houden hun eigen statusselectie, volgorde en productiedag."""
    by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for line in (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__production_date__gte=date_from,
            order__production_date__lte=date_to,
            order__status__in=["processing", "ready_pickup", "ready_shipping"],
        )
        .exclude(custom_text__isnull=True)
        .exclude(custom_text__exact="")
        .exclude(order__is_split_parent=True)
        .select_related("product", "order")
        .order_by("order__production_date", "order__order_number", "product__name")
    ):
        day = line.order.production_date
        if day is not None:
            by_day[day].append(_custom_text_line_entry(line))
    return [{"date": day, "lines": by_day[day]} for day in sorted(by_day)]
