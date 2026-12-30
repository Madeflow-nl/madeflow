"""Make ProductionBatch.tenant NOT NULL after data population."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0019_remove_tenant_default_extra_margin_and_more"),
        ("production", "0005_populate_productionbatch_tenant"),
    ]

    operations = [
        migrations.AlterField(
            model_name="productionbatch",
            name="tenant",
            field=models.ForeignKey(
                help_text="Tenant this batch belongs to.",
                on_delete=django.db.models.deletion.CASCADE,
                related_name="production_batches",
                to="core.tenant",
            ),
        ),
    ]
