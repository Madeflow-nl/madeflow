# Besluit productowner 10 dec 2026 ("1a"): welke allergenen kwamen automatisch bij terwijl de declaratie een
# eigen tekst van de bakker was. Additief en nullable: oude code maakt producten zonder deze kolom.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0098_product_recept_declaratie"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="allergenen_buiten_tekst",
            field=models.JSONField(
                blank=True,
                default=list,
                help_text="Allergeencodes die na een eigen declaratietekst automatisch bijkwamen.",
                null=True,
            ),
        ),
    ]
