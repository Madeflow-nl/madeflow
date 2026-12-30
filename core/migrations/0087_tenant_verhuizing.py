from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0086_baking_reminder"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="verhuisd_naar",
            field=models.URLField(
                blank=True,
                default="",
                help_text="Leeg = niet verhuisd. Anders de webshop waar alles nu staat, bv. https://bestellen.korenschoof.example",
            ),
        ),
        migrations.AddField(
            model_name="tenant",
            name="verhuis_kaart",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="Oud pad naar nieuw pad, gemaakt door copy_tenant_content --samenvoegen.",
            ),
        ),
    ]
