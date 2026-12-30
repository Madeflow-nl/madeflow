"""Add nullable tenant FK to ProductCategory, drop unique on slug."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("products", "0014_product_tenant_notnull"),
    ]

    operations = [
        migrations.AddField(
            model_name="productcategory",
            name="tenant",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="product_categories",
                to="core.tenant",
            ),
        ),
    ]
