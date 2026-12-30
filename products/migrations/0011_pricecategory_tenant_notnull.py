"""Make tenant FK NOT NULL and add unique_together (tenant, slug)."""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("products", "0010_populate_pricecategory_tenant"),
    ]

    operations = [
        # Remove old unique constraint on slug alone
        migrations.AlterField(
            model_name="pricecategory",
            name="slug",
            field=models.SlugField(),
        ),
        # Make tenant NOT NULL
        migrations.AlterField(
            model_name="pricecategory",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="price_categories",
                to="core.tenant",
            ),
        ),
        # Add unique_together
        migrations.AlterUniqueTogether(
            name="pricecategory",
            unique_together={("tenant", "slug")},
        ),
    ]
