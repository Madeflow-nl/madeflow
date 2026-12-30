# Koude blik trein 5 dec 2026, punt 7: 0094 zette single_purpose_voucher zonder db_default.
# Oude code (zonder het veld) die een productcategorie aanmaakt, krijgt dan een NOT NULL-fout,
# zoals in een deploy-venster of na terugdraaien. Alleen een kolomstandaard, geen datamigratie.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0095_stuks_per_batch"),
    ]

    operations = [
        migrations.AlterField(
            model_name="productcategory",
            name="single_purpose_voucher",
            field=models.BooleanField(db_default=False, default=False),
        ),
    ]
