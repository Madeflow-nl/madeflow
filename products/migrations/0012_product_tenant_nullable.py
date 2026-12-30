"""Add nullable tenant FK to Product."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("products", "0011_pricecategory_tenant_notnull"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="tenant",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="products",
                to="core.tenant",
            ),
        ),
    ]
