"""Schakelaars voor ovenscherm en pakbon-printagent.

Nieuwe bakkerijen starten met beide uit. Een bakkerij die al een actief apparaat
heeft, krijgt de bijbehorende schakelaar aan, zodat een werkend ovenscherm of een
werkende printer bij deze migratie niet stilvalt.
"""

from __future__ import annotations

from typing import Any

from django.db import migrations, models


def zet_aan_bij_actief_apparaat(apps: Any, schema_editor: Any) -> None:
    Tenant = apps.get_model("core", "Tenant")
    OvenScreenDevice = apps.get_model("production", "OvenScreenDevice")
    PakbonPrintAgent = apps.get_model("orders", "PakbonPrintAgent")
    met_scherm = OvenScreenDevice.objects.filter(revoked_at__isnull=True).values("tenant_id")
    met_agent = PakbonPrintAgent.objects.filter(revoked_at__isnull=True).values("tenant_id")
    Tenant.objects.filter(pk__in=met_scherm).update(oven_screen_enabled=True)
    Tenant.objects.filter(pk__in=met_agent).update(pakbon_print_enabled=True)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0106_tenant_agent_api_actief"),
        ("production", "0009_oven_screen_device"),
        ("orders", "0077_pakbonprintagent"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="oven_screen_enabled",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "Koppeling voor een ovenscherm bij de ovens: het apparaat leest de "
                    "weekplanning en meldt afgeronde bakken. Uit = de koppeling bestaat niet "
                    "voor deze bakkerij en er kan geen apparaat worden aangemeld. "
                    "Zie docs/features/optionele-onderdelen.md."
                ),
            ),
        ),
        migrations.AddField(
            model_name="tenant",
            name="pakbon_print_enabled",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "Koppeling voor een print-agent die pakbonnen en productielijsten "
                    "automatisch afdrukt op een printer in de bakkerij. Uit = de koppeling "
                    "bestaat niet voor deze bakkerij en er kan geen agent worden aangemeld. "
                    "Zie docs/features/optionele-onderdelen.md."
                ),
            ),
        ),
        migrations.RunPython(zet_aan_bij_actief_apparaat, migrations.RunPython.noop),
    ]
