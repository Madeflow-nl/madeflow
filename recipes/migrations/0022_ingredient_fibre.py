from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("recipes", "0021_populate_nutrition_seed"),
    ]

    operations = [
        migrations.AddField(
            model_name="ingredient",
            name="fibre",
            field=models.DecimalField(
                blank=True,
                decimal_places=1,
                help_text="Vezels in g per 100g",
                max_digits=7,
                null=True,
            ),
        ),
    ]
