"""Prefetch-bewuste prijsopbouw voor de backoffice producten-manage-API.

Bouwt de prijslijst voor alle actieve categorieen vanaf geprefetchte data, zodat
de list-endpoint vlak blijft (constant aantal queries).

Contract:
- `build_price_list` verwacht een product met geprefetchte `prices` en de
  actieve categorieen (met `source_category` geladen). Voor variant-detail
  moet ook `parent__prices` geprefetcht zijn. Zonder prefetch leveren de
  aanroepen gewoon een query op (correct resultaat, alleen niet vlak).
- Ontbreekt een eigen prijs, dan beslist `pricing.services.resolve_price`. Die
  leest zelf de prefetch-cache (sinds 21 nov 2026). Hier stond eerder een eigen
  kopie van die prijsregel; die liep uit de pas (een variant met een uitgezette
  eigen prijs kreeg toch een prijs) en is daarom weg.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pricing.services import resolve_price
from pricing.utils import price_excl_to_incl, quantize_for_display
from products.models import PriceCategory, Product


def build_price_list(
    product: Product,
    active_categories: list[PriceCategory],
    vat_rate: Decimal,
) -> list[dict[str, Any]]:
    """Bouw de prijslijst voor alle actieve categorieen, afgeleide prijzen incl.

    Spiegelt de oude `get_prices`-lus exact: een eigen `ProductPrice` wordt
    direct gebruikt (zonder `is_available`-filter, net als de oude lus), anders
    valt het terug op `resolve_price` (die de prefetch-cache leest). Output
    identiek aan de oude serializer+resolve_price-route.
    """
    price_by_cat = {pp.category_id: pp for pp in product.prices.all()}

    result: list[dict[str, Any]] = []
    for cat in active_categories:
        pp = price_by_cat.get(cat.pk)
        is_derived_category = cat.source_category_id is not None
        has_override = is_derived_category and pp is not None

        if pp is not None:
            excl = pp.price
            is_available = pp.is_available
            is_derived = False
            price_id = pp.pk
        else:
            resolved = resolve_price(product, cat)
            if resolved is None:
                continue
            excl = resolved
            is_available = True
            is_derived = True
            price_id = None

        incl = price_excl_to_incl(excl, vat_rate)
        excl_display = quantize_for_display(excl)
        result.append(
            {
                "id": price_id,
                "category": cat.pk,
                "category_name": cat.name,
                "category_slug": cat.slug,
                "is_default": cat.is_default,
                "display_incl_vat": cat.display_incl_vat,
                "price": str(excl_display),
                "price_excl": str(excl_display),
                "price_incl": str(incl),
                "is_available": is_available,
                "is_derived": is_derived,
                "has_override": has_override,
                "discount_percentage": (
                    str(cat.discount_percentage) if cat.discount_percentage else None
                ),
                "source_category_name": (cat.source_category.name if cat.source_category else None),
            }
        )
    return result
