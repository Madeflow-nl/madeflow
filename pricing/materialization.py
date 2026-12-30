"""Materialization of derived prices into real ProductPrice records.

When a PriceCategory has a source_category + discount_percentage, this module
creates/updates real ProductPrice records so every derived category has concrete
prices that can be toggled, queried, and displayed like any other price.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import TypedDict

from django.db.models import QuerySet

from pricing.utils import derived_price
from products.models import PriceCategory, Product, ProductPrice

logger = logging.getLogger(__name__)


class MaterializeResult(TypedDict):
    created: int
    updated: int
    skipped: int


def _validate_derived_category(price_category: PriceCategory) -> None:
    """Raise ValueError if category is not a derived category."""
    if price_category.source_category is None:
        raise ValueError(f"PriceCategory '{price_category.name}' heeft geen source_category.")
    if price_category.discount_percentage is None:
        raise ValueError(f"PriceCategory '{price_category.name}' heeft geen discount_percentage.")


def _calculate_derived_price(source_price: Decimal, discount_percentage: Decimal) -> Decimal:
    """Calculate derived price from source price and discount percentage."""
    return derived_price(source_price, discount_percentage)


def materialize_derived_prices(
    price_category: PriceCategory,
    products: QuerySet[Product] | list[Product] | None = None,
) -> MaterializeResult:
    """Create/update ProductPrice records for a derived price category.

    For each product with a source-category price:
    - No record exists → create with is_manually_set=False
    - Record exists, is_manually_set=False → update price
    - Record exists, is_manually_set=True → skip (don't overwrite manual)

    Args:
        price_category: Must have source_category + discount_percentage.
        products: Optional subset. Default: all active non-archived products for tenant.

    Returns:
        Counts of created, updated, and skipped records.
    """
    _validate_derived_category(price_category)
    assert price_category.source_category is not None
    assert price_category.discount_percentage is not None

    source = price_category.source_category
    discount = price_category.discount_percentage

    if products is None:
        products = Product.objects.filter(
            tenant=price_category.tenant,
            is_archived=False,
            parent__isnull=True,
        )

    # Prefetch source prices for efficiency
    source_prices = {
        pp.product_id: pp.price
        for pp in ProductPrice.objects.filter(
            product__in=products,
            category=source,
            is_available=True,
        )
    }

    # Prefetch existing derived prices
    existing = {
        pp.product_id: pp
        for pp in ProductPrice.objects.filter(
            product__in=products,
            category=price_category,
        )
    }

    created = 0
    updated = 0
    skipped = 0

    for product in products:
        source_price = source_prices.get(product.pk)
        if source_price is None:
            logger.debug(
                "materialize_skip_no_source product=%s category=%s",
                product.pk,
                source.slug,
            )
            skipped += 1
            continue

        derived_price = _calculate_derived_price(source_price, discount)
        existing_pp = existing.get(product.pk)

        if existing_pp is None:
            ProductPrice.objects.create(
                product=product,
                category=price_category,
                price=derived_price,
                is_available=True,
                is_manually_set=False,
            )
            created += 1
        elif not existing_pp.is_manually_set:
            if existing_pp.price != derived_price:
                existing_pp.price = derived_price
                existing_pp.save(update_fields=["price", "updated_at"])
            updated += 1
        else:
            skipped += 1

    return MaterializeResult(created=created, updated=updated, skipped=skipped)


def reset_derived_prices(
    price_category: PriceCategory, *, include_variants: bool = False
) -> MaterializeResult:
    """Recalculate ALL prices for a derived category, including manual overrides.

    Unlike materialize_derived_prices(), this overwrites is_manually_set=True
    records and resets them to is_manually_set=False.

    Args:
        price_category: Must have source_category + discount_percentage.
        include_variants: When False (default) only top-level products are reset
            (parent__isnull=True), matching historic behaviour. When True the
            tenant's variants are reset too (keuze C "Ja, alles"); a variant is
            reset from its own base price, or skipped if it has none.

    Returns:
        Counts of created, updated, and skipped records.
    """
    _validate_derived_category(price_category)
    assert price_category.source_category is not None
    assert price_category.discount_percentage is not None

    source = price_category.source_category
    discount = price_category.discount_percentage

    products = Product.objects.filter(
        tenant=price_category.tenant,
        is_archived=False,
    )
    if not include_variants:
        products = products.filter(parent__isnull=True)

    source_prices = {
        pp.product_id: pp.price
        for pp in ProductPrice.objects.filter(
            product__in=products,
            category=source,
            is_available=True,
        )
    }

    existing = {
        pp.product_id: pp
        for pp in ProductPrice.objects.filter(
            product__in=products,
            category=price_category,
        )
    }

    created = 0
    updated = 0
    skipped = 0

    for product in products:
        source_price = source_prices.get(product.pk)
        if source_price is None:
            skipped += 1
            continue

        derived_price = _calculate_derived_price(source_price, discount)
        existing_pp = existing.get(product.pk)

        if existing_pp is None:
            ProductPrice.objects.create(
                product=product,
                category=price_category,
                price=derived_price,
                is_available=True,
                is_manually_set=False,
            )
            created += 1
        else:
            existing_pp.price = derived_price
            existing_pp.is_manually_set = False
            existing_pp.save(update_fields=["price", "is_manually_set", "updated_at"])
            updated += 1

    return MaterializeResult(created=created, updated=updated, skipped=skipped)
