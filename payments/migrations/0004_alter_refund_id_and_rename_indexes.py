"""Lijn migratiestaat uit met het Refund-model (drift-correctie).

Geen model-intentwijziging, puur het wegwerken van bestaande divergentie tussen
``0002_refund.py`` en ``payments/models.py``:

1. ``id`` is in 0002 als ``AutoField`` aangemaakt terwijl ``DEFAULT_AUTO_FIELD``
   op ``BigAutoField`` staat -> ``AlterField`` naar ``BigAutoField``.
2. De twee indexes kregen in 0002 expliciete namen die later uit het model zijn
   verdwenen -> ``RenameIndex`` naar de Django auto-hash namen.

Hierdoor wordt ``makemigrations --check`` weer schoon, zodat toekomstige,
echt relevante drift niet langer gemaskeerd wordt.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0003_tenant_payment_settings"),
    ]

    operations = [
        migrations.RenameIndex(
            model_name="refund",
            new_name="payments_re_status_715c3a_idx",
            old_name="payments_re_status_idx",
        ),
        migrations.RenameIndex(
            model_name="refund",
            new_name="payments_re_payment_0f5ef3_idx",
            old_name="payments_re_payment_idx",
        ),
        migrations.AlterField(
            model_name="refund",
            name="id",
            field=models.BigAutoField(
                auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
            ),
        ),
    ]
