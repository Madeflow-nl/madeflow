"""Schema: kleur per keuze voor de stip in de kassa (PLAN_KASSA_ZOALS_DE_DEMO, besloten 3). Additief."""

import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("products", "0092_lijst_verplicht")]

    operations = [
        migrations.AddField(
            model_name="productoption",
            name="kleur",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Optionele kleur voor de stip in de kassa, bijv. #93C47D voor pistache.",
                max_length=7,
                validators=[
                    django.core.validators.RegexValidator(
                        "^#[0-9A-Fa-f]{6}$", "Een kleur is #RRGGBB of leeg."
                    )
                ],
            ),
        ),
    ]
