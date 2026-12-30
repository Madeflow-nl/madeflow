# Koude blik 18 dec 2026, punt 2: 0022 zette system_kind zonder db_default. Oude code
# (zonder het veld) die een klant aanmaakt, krijgt dan een NOT NULL-fout, zoals in een
# deploy-venster of na terugdraaien. Alleen een kolomstandaard, geen datamigratie.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("customers", "0022_eigen_verkooppunt"),
    ]

    operations = [
        migrations.AlterField(
            model_name="customer",
            name="system_kind",
            field=models.CharField(
                choices=[("counter", "Toonbank"), ("intern", "Eigen verkooppunt")],
                db_default="counter",
                default="counter",
                editable=False,
                max_length=10,
            ),
        ),
    ]
