"""Schema: ruimte per tafel (PLAN_KASSA_ZOALS_DE_DEMO, besloten 4). Additief, leeg is geen ruimte."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("kassa", "0025_kassa_uitstraling")]

    operations = [
        migrations.AddField(
            model_name="table",
            name="ruimte",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Ruimte waar de tafel staat, bijv. 'Salon' of 'Terras'; leeg is geen ruimte.",
                max_length=40,
            ),
        ),
    ]
