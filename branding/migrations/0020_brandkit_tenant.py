"""Add nullable tenant OneToOneField to BrandKit."""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("branding", "0019_remove_brandkit_invoice_footer_extra"),
    ]

    operations = [
        migrations.AddField(
            model_name="brandkit",
            name="tenant",
            field=models.OneToOneField(
                blank=True,
                help_text="Tenant waartoe deze BrandKit behoort.",
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="brandkit",
                to="core.tenant",
            ),
        ),
    ]
