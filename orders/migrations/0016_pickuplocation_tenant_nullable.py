"""Add nullable tenant FK to PickupLocation."""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("orders", "0015_dashboardvisit"),
    ]

    operations = [
        migrations.AddField(
            model_name="pickuplocation",
            name="tenant",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="pickup_locations",
                to="core.tenant",
            ),
        ),
    ]
