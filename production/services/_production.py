"""
Production services for combining order quantities with stock production.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django.db.models import Case, CharField, F, Sum, Value, When
from django.db.models.functions import Coalesce

from core.constants import PRODUCTION_OVERVIEW_STATUSES
from core.models import Tenant
from orders.models import OrderCreatedVia, OrderLine
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    PuntAantal,
    TotalData,
)
from production.models import StockProduction
from production.services.order_scope import relevant_production_order_lines
from products.models import Product


def get_order_quantities(tenant: Tenant, production_date: date) -> list[dict[str, Any]]:
    """
    Get product quantities from orders for a given production date.

    Returns list of dicts:
        [{"product_id": int, "product_name": str, "product_sku": str, "order_qty": int}, ...]

    Includes orders met productie-overzicht-statussen (processing, ready_pickup,
    ready_shipping, completed): toont wat er voor de bakdag is gemaakt, ook na voltooien.
    """
    return list(
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__production_date=production_date,
            order__status__in=PRODUCTION_OVERVIEW_STATUSES,
        )
        .exclude(product__exclude_from_production=True)
        .exclude(product__is_shipping_fee=True)
        # Een lopende tafel in de kassa is geen bakwerk.
        .exclude(order__at_open_table=True)
        # Split parents zijn dood voor business logic — alleen audit trail.
        # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
        .exclude(order__is_split_parent=True)
        .values("product_id")
        .annotate(
            product_name=F("product__name"),
            product_sku=F("product__sku"),
            order_qty=Coalesce(Sum("quantity"), Value(0)),
        )
        .order_by("product__name")
    )


def get_stock_quantities(tenant: Tenant, production_date: date) -> list[dict[str, Any]]:
    """
    Get stock production quantities for a given production date.

    Returns list of dicts:
        [{"product_id": int, "product_name": str, "stock_qty": int, "note": str}, ...]
    """
    qs = (
        StockProduction.objects.filter(
            tenant=tenant,
            production_date=production_date,
        )
        .exclude(product__exclude_from_production=True)
        .exclude(product__is_shipping_fee=True)
        .select_related("product")
        .order_by("product__name")
    )

    return [
        {
            "product_id": sp.product_id,
            "product_name": sp.product.name,
            "product_sku": sp.product.sku or "",
            "stock_qty": sp.quantity,
            "note": sp.note,
        }
        for sp in qs
    ]


def get_combined_overview(tenant: Tenant, production_date: date) -> list[dict[str, Any]]:
    """
    Combine order quantities and stock production into one overview.

    Returns list of dicts sorted by product name:
        [{
            "product_id": int,
            "product_name": str,
            "product_sku": str,
            "order_qty": int,
            "stock_qty": int,
            "total_qty": int,
            "note": str,
            "recipe_data": None,  # Hook for future recipe calculations
        }, ...]
    """
    # Get both sources
    order_rows = get_order_quantities(tenant, production_date)
    stock_rows = get_stock_quantities(tenant, production_date)

    # Build lookup by product_id
    combined: dict[int, dict[str, Any]] = {}

    for row in order_rows:
        pid = row["product_id"]
        combined[pid] = {
            "product_id": pid,
            "product_name": row["product_name"],
            "product_sku": row.get("product_sku", ""),
            "order_qty": row["order_qty"],
            "stock_qty": 0,
            "note": "",
            "recipe_data": None,
        }

    for row in stock_rows:
        pid = row["product_id"]
        if pid in combined:
            combined[pid]["stock_qty"] = row["stock_qty"]
            combined[pid]["note"] = row.get("note", "")
        else:
            combined[pid] = {
                "product_id": pid,
                "product_name": row["product_name"],
                "product_sku": row.get("product_sku", ""),
                "order_qty": 0,
                "stock_qty": row["stock_qty"],
                "note": row.get("note", ""),
                "recipe_data": None,
            }

    # Calculate totals and sort
    result = list(combined.values())
    for item in result:
        item["total_qty"] = item["order_qty"] + item["stock_qty"]

    result.sort(key=lambda x: x["product_name"])
    return result


def _has_effective_recipe(product: Product) -> bool:
    """True als het product zelf een recept heeft, of (voor een variant) de parent.

    Varianten delen het recept van het hoofdproduct; de receptberekening schaalt
    via het variant-stuksgewicht. Zonder dit vallen varianten uit het
    bereidingsoverzicht.
    """
    if product.recipe_id is not None:
        return True
    return (
        product.parent_id is not None
        and product.parent is not None
        and product.parent.recipe_id is not None
    )


def _product_display_name(product: Product) -> str:
    """Naam voor het productie-overzicht en de dagkaart.

    Een variant krijgt "Hoofdproduct variantnaam" (bv. "Houthakker 400") zodat
    hij ook in de platte dagkaart (zonder hoofdproduct-kop) eenduidig is.
    """
    if product.parent_id is not None and product.parent is not None and product.variant_name:
        return f"{product.parent.name} {product.variant_name}"
    return product.name


def _resolve_product_category(
    product: Product,
    category_by_product_id: dict[int, tuple[str, int]],
) -> tuple[str, int]:
    """Categorie-naam + display_order voor een product in het productie-overzicht.

    Een variant zonder eigen categorie erft die van de parent (zodat hij bij het
    hoofdproduct staat i.p.v. in 'Overig'); zonder categorie valt het op 'Overig'.
    """
    category = category_by_product_id.get(product.pk)
    if category is None and product.parent_id is not None:
        category = category_by_product_id.get(product.parent_id)
    if category is not None:
        return category
    return "Overig", 0


def _category_map(tenant: Tenant, products: list[Product]) -> dict[int, tuple[str, int]]:
    """Laad eerste eigen en parentcategorie samen in exact één bounded query."""
    product_ids = {product.pk for product in products}
    product_ids.update(product.parent_id for product in products if product.parent_id is not None)
    through_manager: Any = Product.categories.through.objects
    rows = (
        through_manager.filter(
            product_id__in=product_ids,
            productcategory__tenant=tenant,
        )
        .values_list(
            "product_id",
            "productcategory__name",
            "productcategory__display_order",
        )
        .order_by(
            "product_id",
            "productcategory__display_order",
            "productcategory__name",
            "productcategory_id",
        )
    )
    categories: dict[int, tuple[str, int]] = {}
    for product_id, name, display_order in rows:
        categories.setdefault(product_id, (name, display_order))
    return categories


def _besteld_en_intern(
    tenant: Tenant, date_from: date, date_to: date
) -> tuple[dict[tuple[int, date], int], dict[tuple[int, date], tuple[PuntAantal, ...]]]:
    """Besteld per product en dag (alles), plus het interne deel per eigen verkooppunt.

    Eén query: de interne regels krijgen de naam van hun punt als extra groep,
    klantregels groeperen op ``None``. De puntnaam komt van de afhaallocatie,
    niet van de systeemklant, zodat een hernoemd punt meteen goed staat.
    """
    rows = (
        relevant_production_order_lines(tenant=tenant, date_from=date_from, date_to=date_to)
        .annotate(
            intern_punt=Case(
                When(
                    order__created_via=OrderCreatedVia.INTERN,
                    then=Coalesce(F("order__pickup_location__name"), Value("")),
                ),
                default=Value(None),
                output_field=CharField(),
            )
        )
        .order_by()
        .values("product_id", "order__production_date", "intern_punt")
        .annotate(order_qty=Sum("quantity"))
    )
    besteld: dict[tuple[int, date], int] = {}
    per_punt: dict[tuple[int, date], dict[str, int]] = {}
    for row in rows:
        key = (row["product_id"], row["order__production_date"])
        besteld[key] = besteld.get(key, 0) + row["order_qty"]
        if row["intern_punt"] is not None:
            punten = per_punt.setdefault(key, {})
            punten[row["intern_punt"]] = punten.get(row["intern_punt"], 0) + row["order_qty"]
    intern = {
        key: tuple(PuntAantal(naam=naam, aantal=n) for naam, n in sorted(punten.items()))
        for key, punten in per_punt.items()
    }
    return besteld, intern


def eigen_punten_namen(tenant: Tenant, ctx: ProductionContext) -> list[str]:
    """Namen voor de kolom eigen verkooppunten: actieve punten plus punten met aantallen.

    Een gedeactiveerd punt met nog een interne bestelling in de periode blijft zo
    zichtbaar, zodat besteld + winkel + punten altijd het totaal is. Leeg = geen kolom.
    Eén query.
    """
    from orders.models import PickupLocation

    namen = set(
        PickupLocation.objects.filter(
            tenant=tenant, is_eigen_verkooppunt=True, is_active=True
        ).values_list("name", flat=True)
    )
    for categorie in ctx.categories:
        for product in categorie.products:
            for dq in product.per_day.values():
                namen.update(punt.naam for punt in dq.intern_per_punt)
    return sorted(namen)


def get_production_context(tenant: Tenant, date_from: date, date_to: date) -> ProductionContext:
    """
    Build a complete multi-day production context.

    Fetches order quantities and stock production for the given date range
    and groups them by product category. Optimised for max 4 DB queries
    regardless of the number of days or products.

    Args:
        tenant: The tenant to fetch production data for.
        date_from: Start date (inclusive).
        date_to: End date (inclusive).

    Returns:
        ProductionContext with categories, products, and totals.
    """
    # Build list of all days in range
    days: list[date] = []
    current = date_from
    while current <= date_to:
        days.append(current)
        current += timedelta(days=1)

    # ── Bulk query 1: order quantities per product per day, intern per punt ──
    order_lookup, intern_lookup = _besteld_en_intern(tenant, date_from, date_to)

    # ── Bulk query 2: stock quantities per product per day ──
    stock_qs = (
        StockProduction.objects.filter(
            tenant=tenant,
            production_date__range=(date_from, date_to),
        )
        .exclude(product__exclude_from_production=True)
        .exclude(product__is_shipping_fee=True)
    )
    stock_lookup: dict[tuple[int, date], int] = {}
    for sp in stock_qs:
        stock_lookup[(sp.product_id, sp.production_date)] = sp.quantity

    # ── Bulk query 3+4: actieve producten, plus eigen en parentcategorieën ──
    products = list(
        Product.objects.filter(tenant=tenant, is_active=True)
        .exclude(exclude_from_production=True)
        .exclude(is_shipping_fee=True)
        .select_related("recipe", "parent")
    )
    category_by_product_id = _category_map(tenant, products)

    # Ligt het deeg van een dag vast (winkelpot), dan bakt die dag haar
    # vastgelegde totaal: een late bestelling gaat van de winkel-extra af.
    from products.services.prepared_layer import bereide_dagtotalen

    bereid = bereide_dagtotalen(tenant, [p.id for p in products], days)

    # Group products by their first category
    cat_map: dict[str, dict[str, Any]] = {}

    for product in products:
        cat_name, cat_order = _resolve_product_category(product, category_by_product_id)

        if cat_name not in cat_map:
            cat_map[cat_name] = {
                "display_order": cat_order,
                "products": [],
            }

        # Build per-day quantities
        per_day: dict[date, DayQuantities] = {}
        grand_order = 0
        grand_stock = 0

        for day in days:
            oq = order_lookup.get((product.id, day), 0)
            sq = stock_lookup.get((product.id, day), 0)
            vast = bereid.get((product.id, day))
            buiten = 0
            if vast is not None:
                oq, sq = vast.besteld, vast.totaal - vast.besteld
                buiten = vast.buiten_deeg
            punten = intern_lookup.get((product.id, day), ())
            per_day[day] = DayQuantities(
                order_qty=oq,
                stock_qty=sq,
                total=oq + sq,
                intern_qty=sum(punt.aantal for punt in punten),
                intern_per_punt=punten,
                buiten_deeg=buiten,
            )
            grand_order += oq
            grand_stock += sq

        is_variant = product.parent_id is not None
        display_name = _product_display_name(product)

        cat_map[cat_name]["products"].append(
            ProductData(
                product_id=product.id,
                product_name=display_name,
                has_recipe=_has_effective_recipe(product),
                weight_grams=product.weight_grams,
                per_day=per_day,
                grand_total=TotalData(
                    order=grand_order,
                    stock=grand_stock,
                    total=grand_order + grand_stock,
                ),
                parent_id=product.parent_id,
                is_variant=is_variant,
                display_order=product.display_order,
            )
        )

    # Build CategoryData objects
    categories: list[CategoryData] = []

    for cat_name, cat_info in cat_map.items():
        # Groepeer per familie: hoofdproduct eerst, dan zijn varianten eronder
        # (genest), families onderling alfabetisch. Valt terug op de eigen naam
        # als de parent niet in deze categorie staat.
        name_by_id = {p.product_id: p.product_name for p in cat_info["products"]}

        def _family_sort_key(
            p: ProductData, _names: dict[int, str] = name_by_id
        ) -> tuple[Any, ...]:
            if p.is_variant and p.parent_id is not None:
                family_name = _names.get(p.parent_id, p.product_name)
            else:
                family_name = p.product_name
            return (
                family_name.lower(),
                1 if p.is_variant else 0,
                p.display_order,
                p.product_name.lower(),
            )

        cat_info["products"].sort(key=_family_sort_key)

        # Calculate day totals for this category
        cat_day_totals: dict[date, TotalData] = {}
        cat_grand_order = 0
        cat_grand_stock = 0

        for day in days:
            day_order = sum(p.per_day[day].order_qty for p in cat_info["products"])
            day_stock = sum(p.per_day[day].stock_qty for p in cat_info["products"])
            cat_day_totals[day] = TotalData(
                order=day_order, stock=day_stock, total=day_order + day_stock
            )
            cat_grand_order += day_order
            cat_grand_stock += day_stock

        categories.append(
            CategoryData(
                name=cat_name,
                display_order=cat_info["display_order"],
                products=cat_info["products"],
                day_totals=cat_day_totals,
                category_grand_total=TotalData(
                    order=cat_grand_order,
                    stock=cat_grand_stock,
                    total=cat_grand_order + cat_grand_stock,
                ),
            )
        )

    # Sort: by display_order then name, "Overig" always last
    categories.sort(key=lambda c: (c.name == "Overig", c.display_order, c.name))

    # Overall day totals and grand total
    overall_day_totals: dict[date, TotalData] = {}
    overall_order = 0
    overall_stock = 0

    for day in days:
        day_order = sum(cat.day_totals[day].order for cat in categories)
        day_stock = sum(cat.day_totals[day].stock for cat in categories)
        overall_day_totals[day] = TotalData(
            order=day_order, stock=day_stock, total=day_order + day_stock
        )
        overall_order += day_order
        overall_stock += day_stock

    return ProductionContext(
        days=days,
        categories=categories,
        day_totals=overall_day_totals,
        grand_total=TotalData(
            order=overall_order, stock=overall_stock, total=overall_order + overall_stock
        ),
    )
