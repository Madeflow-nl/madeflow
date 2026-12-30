"""Products models package.

Split uit products/models.py voor onderhoudbaarheid:
- _queryset.py: ProductQuerySet (custom QuerySet voor Product).
- category.py: ProductCategory.
- product.py: Product (bewust >400, baseline-entry; god-class).
- product_category_order.py: ProductCategoryOrder (per-categorie webshop-volgorde).
- pricing.py: PriceCategory, VatCategory, ProductPrice.
- option.py: ProductOption, ProductOptionPrice.
- audit.py: ProductChangeLog, ProductRating.
- capacity.py: DailyCapacityOverride.
- dough_pool.py: DoughPool, DoughPoolMember, DoughPoolOverride (deegplafond in kilo's).
- period_limit.py: PeriodCapacityLimit (eenmalige datum-bereik-limiet).
- keuzelijst.py: Keuzelijst en ProductKeuzelijst (ADR-0025, keuzelijsten).
- kennis.py: Kenmerk en ProductVraag (productkennis voor de winkelpagina's).
- translation.py: ProductTranslation (voorbereide vertaalde productteksten).
- choice_translation.py: ProductCategoryTranslation, ProductOptionTranslation.
- download_variant.py: ProductDownloadVariant (pdf van een digitaal product per taal).

Elk model krijgt expliciet `app_label = "products"` zodat Django de
db_table-naam via convention berekent. Cross-module FK's via string-refs
(`"products.Product"`) om import-cycles te voorkomen.
"""

from __future__ import annotations

from ._queryset import ProductQuerySet
from .audit import ProductChangeLog, ProductRating
from .capacity import DailyCapacityOverride
from .category import ProductCategory
from .choice_translation import ProductCategoryTranslation, ProductOptionTranslation
from .dough_pool import (
    DoughPool,
    DoughPoolMember,
    DoughPoolOverride,
    validate_bake_schedule,
)
from .download_variant import ProductDownloadVariant
from .kennis import Kenmerk, ProductVraag
from .keuzelijst import Keuzelijst, ProductKeuzelijst
from .option import ProductOption, ProductOptionPrice
from .period_limit import PeriodCapacityLimit
from .pricing import PriceCategory, ProductPrice, VatCategory
from .product import Product
from .product_category_order import ProductCategoryOrder
from .translation import ProductTranslation

__all__ = [
    "DailyCapacityOverride",
    "DoughPool",
    "DoughPoolMember",
    "DoughPoolOverride",
    "Kenmerk",
    "Keuzelijst",
    "PeriodCapacityLimit",
    "PriceCategory",
    "Product",
    "ProductCategory",
    "ProductCategoryOrder",
    "ProductCategoryTranslation",
    "ProductDownloadVariant",
    "ProductKeuzelijst",
    "ProductChangeLog",
    "ProductOption",
    "ProductOptionPrice",
    "ProductOptionTranslation",
    "ProductPrice",
    "ProductQuerySet",
    "ProductRating",
    "ProductTranslation",
    "ProductVraag",
    "VatCategory",
    "validate_bake_schedule",
]
