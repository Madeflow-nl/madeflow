"""Stap 2 van 3: bestaande facturen een uniek pay_token geven.

Batched (bulk_update per 500) zodat een grote factuurtabel de migratie niet laat
omvallen. Terug is een noop: de kolom verdwijnt sowieso bij het terugdraaien van
0071, en tokens weggooien zou werkende betaal-URL's breken.
"""

from django.db import migrations


def backfill(apps, schema_editor):
    from orders.services.invoice_pay_token import backfill_pay_tokens

    Invoice = apps.get_model("orders", "Invoice")
    backfill_pay_tokens(Invoice)


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0071_invoice_pay_token"),
    ]

    operations = [
        migrations.RunPython(backfill, reverse_code=migrations.RunPython.noop),
    ]
