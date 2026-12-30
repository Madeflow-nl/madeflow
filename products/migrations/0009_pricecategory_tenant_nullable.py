"""Add nullable tenant FK to PriceCategory."""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("products", "0008_product_recipe_synced_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="pricecategory",
            name="tenant",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="price_categories",
                to="core.tenant",
            ),
        ),
    ]
