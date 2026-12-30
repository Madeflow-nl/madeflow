"""Make tenant NOT NULL on BakerySettings + relax required fields for auto-creation."""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0024_populate_tenant_on_maintenancestate"),
        ("site_settings", "0003_populate_tenant_on_bakerysettings"),
    ]

    operations = [
        migrations.AlterField(
            model_name="bakerysettings",
            name="tenant",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="bakery_settings",
                to="core.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="bakerysettings",
            name="address_line1",
            field=models.CharField(blank=True, help_text="Street address line 1", max_length=255),
        ),
        migrations.AlterField(
            model_name="bakerysettings",
            name="postcode",
            field=models.CharField(blank=True, help_text="Postal code", max_length=32),
        ),
        migrations.AlterField(
            model_name="bakerysettings",
            name="city",
            field=models.CharField(blank=True, help_text="City", max_length=255),
        ),
    ]
