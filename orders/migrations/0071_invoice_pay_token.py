"""Stap 1 van 3: pay_token-kolom toevoegen, nog zonder unique-constraint.

Drie-staps-patroon uit de Django-docs (migrations-that-add-unique-fields): een
callable default vult bij AddField NIET per rij, dus eerst een lege kolom, dan de
backfill (0072), dan pas unique (0073).
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0070_alter_order_payment_method"),
    ]

    operations = [
        migrations.AddField(
            model_name="invoice",
            name="pay_token",
            field=models.CharField(
                default="",
                help_text=(
                    "Onraadbaar 32-hex token voor de publieke betaalpagina van deze factuur. "
                    "Wordt bij aanmaken gezet en nooit handmatig ingevuld."
                ),
                max_length=32,
            ),
        ),
    ]
