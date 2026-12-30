"""Regelsom op de dagomzet (PLAN_DAGOMZET_CENT).

Bestaande records krijgen ``total_excl_vat``: tot deze wijziging was dat precies
de som van de regels, dus de upsell-guard en integriteitscheck blijven kloppen.
En ``incl_grondslag_betaald = False``: ze zijn met de oude rekenwijze geboekt, dus
een latere terugboeking (annulering, factuur achteraf) moet die spiegelen.
"""

from decimal import Decimal

from django.db import migrations, models
from django.db.models import F


def vul_regelsom(apps, schema_editor):  # type: ignore[no-untyped-def]
    DailyRevenue = apps.get_model("orders", "DailyRevenue")
    DailyRevenue.objects.update(lines_excl_vat=F("total_excl_vat"), incl_grondslag_betaald=False)


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0093_digitaal"),
    ]

    operations = [
        migrations.AddField(
            model_name="dailyrevenue",
            name="lines_excl_vat",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("0.00"),
                help_text=(
                    "Som van de regelbedragen excl. btw, met teken. Telt op over dagomzet en "
                    "correcties; in de incl-stand kan total_excl_vat er afrondingscenten naast "
                    "liggen (grondslag = betaald min btw). Basis voor upsell-guard en integriteit."
                ),
                max_digits=10,
            ),
        ),
        migrations.AddField(
            model_name="dailyrevenue",
            name="incl_grondslag_betaald",
            field=models.BooleanField(
                default=True,
                help_text=(
                    "Rekenwijze van de boeking. Waar: in de incl-stand is de grondslag betaald min "
                    "btw (PLAN_DAGOMZET_CENT). Onwaar: boeking van daarvoor, grondslag = regelsom. "
                    "Een terugboeking volgt de rekenwijze van de boeking die ze terugdraait."
                ),
            ),
        ),
        migrations.RunPython(vul_regelsom, migrations.RunPython.noop),
    ]
