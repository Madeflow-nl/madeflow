from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("products", "0073_kleine_bestelling_toeslag"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="niet_per_post",
            field=models.BooleanField(
                default=False,
                help_text="Aan = alleen afhalen (bijv. vers brood); de postwinkel toont het niet.",
            ),
        ),
    ]
