"""Make ShowcaseCard.tenant NOT NULL and remove blank=True.

Existing rows with null tenant get assigned to the first tenant.
"""

import django.db.models.deletion
from django.db import migrations, models


def populate_null_tenants(apps, schema_editor):
    ShowcaseCard = apps.get_model("branding", "ShowcaseCard")
    Tenant = apps.get_model("core", "Tenant")
    null_cards = ShowcaseCard.objects.filter(tenant__isnull=True)
    if null_cards.exists():
        default_tenant = Tenant.objects.first()
        if default_tenant:
            null_cards.update(tenant=default_tenant)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0019_remove_tenant_default_extra_margin_and_more"),
        ("branding", "0026_brandkit_order_welcome_line1_and_more"),
    ]

    operations = [
        migrations.RunPython(populate_null_tenants, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="showcasecard",
            name="tenant",
            field=models.ForeignKey(
                help_text="Tenant this showcase card belongs to.",
                on_delete=django.db.models.deletion.CASCADE,
                related_name="showcase_cards",
                to="core.tenant",
            ),
        ),
    ]
