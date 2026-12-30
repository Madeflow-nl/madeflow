"""Data migration: create default VAT and Price categories."""

from __future__ import annotations

from decimal import Decimal

from django.db import migrations


def create_vat_categories(apps, schema_editor):
    """Create default VAT categories."""
    VatCategory = apps.get_model("products", "VatCategory")
    VatCategory.objects.get_or_create(
        slug="laag",
        defaults={"name": "Laag", "rate": Decimal("0.09")},
    )
    VatCategory.objects.get_or_create(
        slug="hoog",
        defaults={"name": "Hoog", "rate": Decimal("0.21")},
    )


def create_price_categories(apps, schema_editor):
    """Create default price categories."""
    PriceCategory = apps.get_model("products", "PriceCategory")
    PriceCategory.objects.get_or_create(
        slug="retail",
        defaults={"name": "Retail", "price_includes_vat": True},
    )


class Migration(migrations.Migration):
    dependencies = [
        ("products", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(create_vat_categories, migrations.RunPython.noop),
        migrations.RunPython(create_price_categories, migrations.RunPython.noop),
    ]
