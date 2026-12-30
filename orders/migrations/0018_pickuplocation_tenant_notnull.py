"""Make tenant FK NOT NULL and add unique_together (tenant, name)."""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("orders", "0017_populate_pickuplocation_tenant"),
    ]

    operations = [
        # Remove old unique constraint on name alone
        migrations.AlterField(
            model_name="pickuplocation",
            name="name",
            field=models.CharField(
                help_text='Location name (e.g., "Main Shop", "Saturday Market")',
                max_length=200,
            ),
        ),
        # Make tenant NOT NULL
        migrations.AlterField(
            model_name="pickuplocation",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="pickup_locations",
                to="core.tenant",
            ),
        ),
        # Add unique_together
        migrations.AlterUniqueTogether(
            name="pickuplocation",
            unique_together={("tenant", "name")},
        ),
    ]
