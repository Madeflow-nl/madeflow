"""Make tenant FK NOT NULL on Order."""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("orders", "0020_populate_order_tenant"),
    ]

    operations = [
        migrations.AlterField(
            model_name="order",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="orders",
                to="core.tenant",
            ),
        ),
    ]
