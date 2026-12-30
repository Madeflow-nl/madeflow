# Generated manually — adds validate_tenant_slug to Tenant.slug

from django.db import migrations, models

import core.models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0037_activitylog"),
    ]

    operations = [
        migrations.AlterField(
            model_name="tenant",
            name="slug",
            field=models.SlugField(
                unique=True,
                validators=[core.models.validate_tenant_slug],
            ),
        ),
    ]
