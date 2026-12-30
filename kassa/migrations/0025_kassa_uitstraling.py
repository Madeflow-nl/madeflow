from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("kassa", "0024_toestel_is_balie"),
    ]

    operations = [
        migrations.AddField(
            model_name="kassasettings",
            name="kleurset",
            field=models.CharField(
                choices=[
                    ("huisstijl", "Huisstijl van de zaak"),
                    ("korenbruin", "Korenbruin"),
                    ("kers", "Kers"),
                    ("pistache", "Pistache"),
                    ("zee", "Zee"),
                ],
                default="huisstijl",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="kassasettings",
            name="logo_tonen",
            field=models.BooleanField(
                default=True, help_text="Het logo van de zaak staat linksboven in de kassa."
            ),
        ),
        migrations.AddField(
            model_name="kassasettings",
            name="tegels",
            field=models.CharField(
                choices=[("foto", "Met foto"), ("tekst", "Alleen tekst")],
                default="foto",
                max_length=10,
            ),
        ),
    ]
