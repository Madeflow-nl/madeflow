"""Make ProductCategory.tenant NOT NULL, add unique_together, drop old unique on slug."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
        ("products", "0016_populate_productcategory_tenant"),
    ]

    operations = [
        migrations.AlterField(
            model_name="productcategory",
            name="tenant",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="product_categories",
                to="core.tenant",
            ),
        ),
        migrations.AlterField(
            model_name="productcategory",
            name="slug",
            field=models.SlugField(max_length=100),
        ),
        migrations.AlterUniqueTogether(
            name="productcategory",
            unique_together={("tenant", "slug")},
        ),
    ]
