"""Data migration: convert all ProductPrice and ProductOption values to canonical excl BTW.

Forward: for categories where display_incl_vat=True, divide prices by (1 + vat_rate).
Reverse: multiply back to restore incl BTW values.
"""

from __future__ import annotations

import logging
from decimal import Decimal

from django.db import migrations

logger = logging.getLogger(__name__)

TWO_PLACES = Decimal("0.01")


def convert_prices_to_excl(apps, schema_editor):
    """Convert ProductPrice and ProductOption values from incl to excl BTW."""
    ProductPrice = apps.get_model("products", "ProductPrice")
    ProductOption = apps.get_model("products", "ProductOption")

    # ── ProductPrice ────────────────────────────────────────────────
    for pp in ProductPrice.objects.select_related("category", "product__vat_category").all():
        if not pp.category.display_incl_vat:
            continue  # already excl, no conversion needed

        vat_cat = pp.product.vat_category
        if vat_cat is None:
            logger.warning(
                "ProductPrice %s (product=%s) has no vat_category, skipping conversion.",
                pp.pk,
                pp.product_id,
            )
            continue

        rate = vat_cat.rate
        pp.price = (pp.price / (1 + rate)).quantize(TWO_PLACES)
        pp.save(update_fields=["price"])

    # ── ProductOption ───────────────────────────────────────────────
    # Convert options for products that have at least one retail
    # (display_incl_vat=True) category price.
    for opt in ProductOption.objects.select_related("product__vat_category").all():
        vat_cat = opt.product.vat_category
        if vat_cat is None:
            logger.warning(
                "ProductOption %s (product=%s) has no vat_category, skipping conversion.",
                opt.pk,
                opt.product_id,
            )
            continue

        # Only convert if the product has at least one incl-vat category
        has_incl_category = ProductPrice.objects.filter(
            product=opt.product, category__display_incl_vat=True
        ).exists()
        if not has_incl_category:
            continue

        rate = vat_cat.rate
        opt.price_adjustment = (opt.price_adjustment / (1 + rate)).quantize(TWO_PLACES)
        opt.save(update_fields=["price_adjustment"])


def convert_prices_to_incl(apps, schema_editor):
    """Reverse: convert ProductPrice and ProductOption values from excl back to incl BTW."""
    ProductPrice = apps.get_model("products", "ProductPrice")
    ProductOption = apps.get_model("products", "ProductOption")

    # ── ProductPrice ────────────────────────────────────────────────
    for pp in ProductPrice.objects.select_related("category", "product__vat_category").all():
        if not pp.category.display_incl_vat:
            continue

        vat_cat = pp.product.vat_category
        if vat_cat is None:
            continue

        rate = vat_cat.rate
        pp.price = (pp.price * (1 + rate)).quantize(TWO_PLACES)
        pp.save(update_fields=["price"])

    # ── ProductOption ───────────────────────────────────────────────
    for opt in ProductOption.objects.select_related("product__vat_category").all():
        vat_cat = opt.product.vat_category
        if vat_cat is None:
            continue

        has_incl_category = ProductPrice.objects.filter(
            product=opt.product, category__display_incl_vat=True
        ).exists()
        if not has_incl_category:
            continue

        rate = vat_cat.rate
        opt.price_adjustment = (opt.price_adjustment * (1 + rate)).quantize(TWO_PLACES)
        opt.save(update_fields=["price_adjustment"])


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0035_remove_pricecategory_price_includes_vat_and_more"),
    ]

    operations = [
        migrations.RunPython(
            convert_prices_to_excl,
            reverse_code=convert_prices_to_incl,
        ),
    ]
