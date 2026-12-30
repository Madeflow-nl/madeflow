"""Make tenant FK NOT NULL on Customer."""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("customers", "0006_populate_customer_tenant"),
    ]

    operations = [
        migrations.AlterField(
            model_name="customer",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="customers",
                to="core.tenant",
            ),
        ),
    ]
