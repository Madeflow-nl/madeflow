"""Samenvoegen van twee parallelle 0113-migraties (merge feature-pinvandaag-koppeling naar feature).

Geen schemawijziging: 0113_betaalwijze_ccv_label_extern (label "Pin (extern)") en
0113_order_accountkorting_bij_plaatsen raken elkaar niet.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0113_betaalwijze_ccv_label_extern"),
        ("orders", "0113_order_accountkorting_bij_plaatsen"),
    ]

    operations = []
