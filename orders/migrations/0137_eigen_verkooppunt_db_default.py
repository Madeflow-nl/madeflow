# Koude blik 18 dec 2026, punt 2: 0134 zette is_eigen_verkooppunt zonder db_default. Oude
# code (zonder het veld) die een locatie aanmaakt, krijgt dan een NOT NULL-fout, zoals in
# een deploy-venster of na terugdraaien. Alleen een kolomstandaard, geen datamigratie.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0136_interne_retour_verkleint_voorstel"),
    ]

    operations = [
        migrations.AlterField(
            model_name="pickuplocation",
            name="is_eigen_verkooppunt",
            field=models.BooleanField(
                db_default=False,
                default=False,
                help_text="Eigen verkooppunt: interne bestellingen zonder omzet.",
            ),
        ),
    ]
