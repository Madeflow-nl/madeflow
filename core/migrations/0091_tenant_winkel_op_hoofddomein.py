from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0090_tenantstaff_session_generation"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="winkel_op_hoofddomein",
            field=models.BooleanField(
                default=True,
                help_text=(
                    "Alleen bij de bestelmodule. Aan: winkelpagina's op het hoofddomein via de "
                    "proxy. Uit: in de webshop op bestellen.{domein}; de website stuurt /winkel/ "
                    "door (301)."
                ),
            ),
        ),
    ]
