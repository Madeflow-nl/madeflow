"""Data migration: pad existing prijs-waarden naar 6 decimal precision.

Forward: loopt door bestaande ProductPrice, ProductOption en Product records
en past `.quantize(Decimal("0.000001"))` toe. Functioneel een no-op want het
schema in 0045 cast bestaande waarden al automatisch (1.83 -> 1.830000), maar
deze migratie maakt de storage-canon expliciet en geeft een audit-hook.

Reverse: no-op. De 6-decimal-data blijft staan (precisie verlies acceptabel
maar niet nodig).

Zie ADR-0006 voor de canon-regel.
"""

from __future__ import annotations

import logging
from decimal import Decimal

from django.db import migrations

logger = logging.getLogger(__name__)

MICROS = Decimal("0.000001")


def pad_prices_to_6dec(apps, schema_editor):
    """Quantize ProductPrice.price, ProductOption.price_adjustment, Product.custom_text_fee."""
    ProductPrice = apps.get_model("products", "ProductPrice")
    ProductOption = apps.get_model("products", "ProductOption")
    Product = apps.get_model("products", "Product")

    # ProductPrice.price
    pp_total = ProductPrice.objects.count()
    pp_updated = 0
    for pp in ProductPrice.objects.iterator(chunk_size=500):
        new_value = pp.price.quantize(MICROS)
        if new_value == pp.price and pp.price.as_tuple().exponent == -6:
            continue
        pp.price = new_value
        pp.save(update_fields=["price"])
        pp_updated += 1
    logger.info("Padded %d / %d ProductPrice records to 6 decimals.", pp_updated, pp_total)

    # ProductOption.price_adjustment
    po_total = ProductOption.objects.count()
    po_updated = 0
    for opt in ProductOption.objects.iterator(chunk_size=500):
        new_value = opt.price_adjustment.quantize(MICROS)
        if new_value == opt.price_adjustment and opt.price_adjustment.as_tuple().exponent == -6:
            continue
        opt.price_adjustment = new_value
        opt.save(update_fields=["price_adjustment"])
        po_updated += 1
    logger.info("Padded %d / %d ProductOption records to 6 decimals.", po_updated, po_total)

    # Product.custom_text_fee (nullable, alleen records met fee > 0 of niet-NULL)
    pr_qs = Product.objects.filter(custom_text_fee__isnull=False)
    pr_total = pr_qs.count()
    pr_updated = 0
    for product in pr_qs.iterator(chunk_size=500):
        new_value = product.custom_text_fee.quantize(MICROS)
        if (
            new_value == product.custom_text_fee
            and product.custom_text_fee.as_tuple().exponent == -6
        ):
            continue
        product.custom_text_fee = new_value
        product.save(update_fields=["custom_text_fee"])
        pr_updated += 1
    logger.info(
        "Padded %d / %d Product.custom_text_fee records to 6 decimals.", pr_updated, pr_total
    )


def reverse_noop(apps, schema_editor):
    """Reverse: no-op. Data blijft op 6 decimal."""
    return


class Migration(migrations.Migration):
    """Idempotente data-padding naar 6 decimalen. Zie ADR-0006."""

    dependencies = [
        ("products", "0045_pricing_precision_6dec"),
    ]

    operations = [
        migrations.RunPython(pad_prices_to_6dec, reverse_code=reverse_noop),
    ]
