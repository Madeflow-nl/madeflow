"""Schema: elke keuze zit in een lijst; ``product`` wordt optioneel (ADR-0025 Regel 6).

``product`` blijft bestaan voor de lijst "Opties" van een product; weghalen volgt in een later
opruimplan (PLAN_KEUZELIJSTEN, checkplan 28 nov 2026).
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("products", "0091_opties_naar_lijst")]

    operations = [
        migrations.AlterField(
            model_name="productoption",
            name="lijst",
            field=models.ForeignKey(
                help_text="De keuzelijst waar deze keuze in staat (ADR-0025).",
                on_delete=django.db.models.deletion.CASCADE,
                related_name="keuzes",
                to="products.keuzelijst",
            ),
        ),
        migrations.AlterField(
            model_name="productoption",
            name="product",
            field=models.ForeignKey(
                blank=True,
                help_text="Alleen bij de eigen lijst Opties van een product; een gedeelde keuze heeft er geen.",
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="options",
                to="products.product",
            ),
        ),
    ]
