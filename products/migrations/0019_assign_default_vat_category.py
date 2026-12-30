from __future__ import annotations

from decimal import Decimal

from django.db import migrations


def assign_default_vat_category(apps, schema_editor):
    """Assign 'Laag' (9%) VAT category to all products that have none."""
    Product = apps.get_model("products", "Product")
    VatCategory = apps.get_model("products", "VatCategory")

    laag, _ = VatCategory.objects.get_or_create(
        slug="laag",
        defaults={"name": "Laag", "rate": Decimal("0.0900")},
    )

    Product.objects.filter(vat_category__isnull=True).update(vat_category=laag)


class Migration(migrations.Migration):
    dependencies = [
        ("products", "0018_sku_unique_per_tenant"),
    ]

    operations = [
        migrations.RunPython(
            assign_default_vat_category,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
