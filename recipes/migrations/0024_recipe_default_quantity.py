from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("recipes", "0023_backfill_is_main_dough_ingredient"),
    ]

    operations = [
        migrations.AddField(
            model_name="recipe",
            name="default_quantity",
            field=models.PositiveIntegerField(
                default=1,
                help_text="Default batch-grootte voor productie (aantal stuks)",
            ),
        ),
    ]
