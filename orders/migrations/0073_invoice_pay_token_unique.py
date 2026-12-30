"""Stap 3 van 3: pay_token uniek maken en de callable default vastleggen.

Vanaf hier krijgt elke nieuwe factuur zijn eigen token bij aanmaken; de
unique-index is het fail-closed vangnet tegen een dubbel token (twee facturen op
dezelfde betaal-URL).
"""

from django.db import migrations, models

import orders.services.invoice_pay_token


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0072_backfill_invoice_pay_token"),
    ]

    operations = [
        migrations.AlterField(
            model_name="invoice",
            name="pay_token",
            field=models.CharField(
                default=orders.services.invoice_pay_token.make_pay_token,
                help_text=(
                    "Onraadbaar 32-hex token voor de publieke betaalpagina van deze factuur. "
                    "Wordt bij aanmaken gezet en nooit handmatig ingevuld."
                ),
                max_length=32,
                unique=True,
            ),
        ),
    ]
