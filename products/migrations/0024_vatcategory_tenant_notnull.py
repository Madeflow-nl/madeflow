"""Make VatCategory.tenant NOT NULL, replace global unique slug with unique_together."""

from __future__ import annotations

import re

import django.db.models.deletion
from django.db import migrations, models


def normalize_slugs(apps, schema_editor):
    """Strip tenant-id suffixes from temporary slugs (e.g. 'laag-3' -> 'laag')."""
    VatCategory = apps.get_model("products", "VatCategory")
    pattern = re.compile(r"^(.+)-\d+$")
    for vc in VatCategory.objects.all():
        match = pattern.match(vc.slug)
        if match:
            vc.slug = match.group(1)
            vc.save(update_fields=["slug"])


def reverse_noop(apps, schema_editor):
    """Reverse is a no-op."""


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0030_add_featured_product_count_to_tenant"),
        ("products", "0023_populate_vatcategory_tenant"),
    ]

    operations = [
        # 1. Drop global unique on slug
        migrations.AlterField(
            model_name="vatcategory",
            name="slug",
            field=models.SlugField(),
        ),
        # 2. Normalize temporary slugs (e.g. 'laag-3' -> 'laag')
        migrations.RunPython(normalize_slugs, reverse_noop, elidable=True),
        # 3. Make tenant NOT NULL
        migrations.AlterField(
            model_name="vatcategory",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="vat_categories",
                to="core.tenant",
            ),
        ),
        # 4. Add unique_together (tenant, slug)
        migrations.AlterUniqueTogether(
            name="vatcategory",
            unique_together={("tenant", "slug")},
        ),
    ]
