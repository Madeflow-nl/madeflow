"""Make Product.tenant NOT NULL."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("products", "0013_populate_product_tenant"),
    ]

    operations = [
        migrations.AlterField(
            model_name="product",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="products",
                to="core.tenant",
            ),
        ),
    ]
