"""Make tenant NOT NULL on MaintenanceState (data migration already filled all rows)."""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0024_populate_tenant_on_maintenancestate"),
    ]

    operations = [
        migrations.AlterField(
            model_name="maintenancestate",
            name="tenant",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="maintenance_state",
                to="core.tenant",
            ),
        ),
    ]
