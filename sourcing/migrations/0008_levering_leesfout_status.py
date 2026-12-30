from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("sourcing", "0007_supplieringredientalias_is_organic"),
    ]

    operations = [
        migrations.AddField(
            model_name="levering",
            name="leesfout",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Foutmelding als de pakbon niet gelezen kon worden.",
                max_length=255,
            ),
        ),
        migrations.AlterField(
            model_name="levering",
            name="status",
            field=models.CharField(
                choices=[
                    ("concept", "Concept"),
                    ("bevestigd", "Bevestigd"),
                    ("mislukt", "Mislukt"),
                    ("annuleerd", "Geannuleerd"),
                ],
                default="concept",
                max_length=10,
            ),
        ),
    ]
