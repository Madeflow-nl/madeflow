"""
Make Customer.price_category NOT NULL.

1. Data migration: set all null price_category to the "retail" PriceCategory.
2. Schema migration: remove null=True / blank=True from the field.
"""

import django.db.models.deletion
from django.db import migrations, models


def set_null_to_retail(apps, schema_editor):
    """Assign the 'retail' PriceCategory to customers that have null."""
    Customer = apps.get_model("customers", "Customer")
    PriceCategory = apps.get_model("products", "PriceCategory")
    retail = PriceCategory.objects.get(slug="retail")
    Customer.objects.filter(price_category__isnull=True).update(price_category=retail)


class Migration(migrations.Migration):

    dependencies = [
        ("customers", "0003_customer_note"),
        ("products", "0002_create_defaults"),
    ]

    operations = [
        migrations.RunPython(set_null_to_retail, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="customer",
            name="price_category",
            field=models.ForeignKey(
                help_text="Prijscategorie voor deze klant.",
                on_delete=django.db.models.deletion.PROTECT,
                to="products.pricecategory",
            ),
        ),
    ]
