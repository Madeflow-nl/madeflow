"""Vul het pakket bij boekingen die al in een boekhoudpakket staan.

Elke factuur en dagomzet met een extern id krijgt het pakket van de koppeling van zijn tenant.
Tot nu toe had een tenant hooguit één pakket, dus dat is het pakket waarin de boeking staat.
"""

from django.db import migrations


def fill(apps, schema_editor):
    config_model = apps.get_model("orders", "AccountingConfig")
    for config in config_model.objects.exclude(provider=""):
        for name in ("Invoice", "DailyRevenue"):
            apps.get_model("orders", name).objects.filter(
                tenant_id=config.tenant_id, accounting_provider=""
            ).exclude(accounting_external_id="").update(accounting_provider=config.provider)


def clear(apps, schema_editor):
    for name in ("Invoice", "DailyRevenue"):
        apps.get_model("orders", name).objects.exclude(accounting_provider="").update(
            accounting_provider=""
        )


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0111_books_from_and_provider"),
    ]

    operations = [
        migrations.RunPython(fill, clear),
    ]
