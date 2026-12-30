# Koude blik 4d75c0e1a, H1: bewaar de declaratie zoals MadeFlow hem laatst uit het recept schreef.
# Additief: een lege kolom (oude code blijft werken). De vulling zet hem alleen op producten waarvan
# de tekst nu gelijk is aan wat het recept nu geeft (die volgt het recept aantoonbaar). De rest
# blijft leeg: dan weet MadeFlow niet dat hij de tekst schreef en blijft die staan tot "Sync nu"
# (``_declaratie_volgt``; niet raden uit de tekst, besluit productowner 10 dec 2026 "2a").
#
# De declaratie kan niet bevroren worden (zelfde reden als recipes 0051): de live helper
# ``recipes.services.sync_products._build_ingredients_text``. Een fout bij één product laat dat
# product leeg; dat is de oude stand, geen verlies. Zelfstandig (koude blik f87a5ff34, L3): zonder
# producten raakt de vulling geen live code (een verse database), en ontbreekt de helper later
# (hernoemd of weg), dan blijft alles leeg in plaats van dat ``migrate`` breekt.

from typing import Any

from django.db import DEFAULT_DB_ALIAS, migrations, models, transaction


def vul(apps: Any, schema_editor: Any) -> None:
    Product = apps.get_model("products", "Product")
    rijen = list(
        Product.objects.filter(recipe__isnull=False, recipe_synced_at__isnull=False)
        .exclude(ingredients_text="")
        .values_list("pk", "recipe_id", "ingredients_text")
    )
    if not rijen:
        return
    try:
        from recipes.models import Recipe
        from recipes.services.sync_products import _build_ingredients_text
    except ImportError:  # zie kop: leeg laten is de oude stand
        return
    alias = schema_editor.connection.alias if schema_editor is not None else DEFAULT_DB_ALIAS
    teksten: dict[int, str | None] = {}
    for pk, recipe_id, tekst in rijen:
        if recipe_id not in teksten:
            try:
                # Savepoint per recept (koude blik M2): een databasefout in de helper draait alleen
                # dit recept terug; op Postgres breekt hij anders de hele migratietransactie.
                with transaction.atomic(using=alias):
                    teksten[recipe_id] = _build_ingredients_text(Recipe.objects.get(pk=recipe_id))
            except Exception:  # noqa: BLE001 - zie kop: leeg laten is de oude stand
                teksten[recipe_id] = None
        recept_tekst = teksten[recipe_id]
        if recept_tekst and recept_tekst.strip() == tekst.strip():
            Product.objects.filter(pk=pk).update(recipe_ingredients_text=tekst)


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0097_product_hele_batches"),
        ("recipes", "0056_stuk_met_verlies_van_het_deeg"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="recipe_ingredients_text",
            field=models.CharField(
                blank=True,
                help_text="Ingrediëntendeclaratie zoals laatst uit het recept geschreven (leeg = onbekend).",
                max_length=500,
                null=True,
            ),
        ),
        migrations.RunPython(vul, migrations.RunPython.noop),
    ]
