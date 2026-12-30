"""Make BrandKit.tenant NOT NULL after data migration."""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("branding", "0021_populate_brandkit_tenant"),
    ]

    operations = [
        migrations.AlterField(
            model_name="brandkit",
            name="tenant",
            field=models.OneToOneField(
                help_text="Tenant waartoe deze BrandKit behoort.",
                on_delete=django.db.models.deletion.CASCADE,
                related_name="brandkit",
                to="core.tenant",
            ),
        ),
    ]
