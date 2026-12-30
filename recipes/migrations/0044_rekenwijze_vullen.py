"""Vul de rekenwijze van bestaande recepten en koppelingen (ADR-0027).

Alleen waar het deeg eenduidig is: dan is de rekenwijze precies de modus die de rekenmotor nu
al kiest, en verandert er geen gram. Niet-eenduidige degen blijven leeg; het commando
`recept_rekenwijze --tenant <slug>` laat zien welke dat zijn.

De regel hieronder is een bevroren kopie van `recipes.services.calc.rekenwijze.bepaal` van
5 december 2026. Niet meebewegen met latere wijzigingen: een migratie beschrijft één moment.
"""

from decimal import Decimal

from django.db import migrations

NUL = Decimal("0")


def _is_rest(k):
    return k["role"] == "basisdeeg" and k["percentage"] is None and k["amount_grams"] is None


def _variant(regels, koppels):
    rest = [k for k in koppels if _is_rest(k)]
    if len(rest) != 1 or not rest[0]["kind_meel"]:
        return None
    if any(r["percentage"] is None for r in regels):
        return None
    if any(k["percentage"] is None for k in koppels if not _is_rest(k)):
        return None
    return "pct", ["rest" if _is_rest(k) else "pct" for k in koppels]


def _procentdeeg(regels, koppels):
    if not any(r["is_flour"] and r["percentage"] for r in regels):
        return None
    if any(r["percentage"] is None for r in regels):
        return None
    if any(k["percentage"] is None for k in koppels):
        return None
    return "pct", ["pct" for _ in koppels]


def _gramdeeg(regels, koppels):
    if not regels and not koppels:
        return None
    if any(r["amount_grams"] is None for r in regels):
        return None
    if any(k["amount_grams"] is None for k in koppels):
        return None
    return "gram", ["gram" for _ in koppels]


def bepaal(regels, koppels):
    """(rekenwijze recept, rekenwijze per koppel) of None als het deeg niet eenduidig is."""
    if any(_is_rest(k) for k in koppels):
        return _variant(regels, koppels)
    som = sum((r["percentage"] or NUL for r in regels), NUL) + sum(
        (k["percentage"] or NUL for k in koppels), NUL
    )
    return _procentdeeg(regels, koppels) if som > NUL else _gramdeeg(regels, koppels)


def vul(apps, schema_editor):
    Recipe = apps.get_model("recipes", "Recipe")
    RecipeIngredient = apps.get_model("recipes", "RecipeIngredient")
    RecipeComposition = apps.get_model("recipes", "RecipeComposition")

    regels = {}
    for r in RecipeIngredient.objects.values("recipe_id", "percentage", "amount_grams", "is_flour"):
        regels.setdefault(r["recipe_id"], []).append(r)
    met_meel = {recept_id for recept_id, rs in regels.items() if any(r["is_flour"] for r in rs)}
    koppels = {}
    for k in RecipeComposition.objects.order_by("display_order", "pk").values(
        "pk", "parent_recipe_id", "child_recipe_id", "role", "percentage", "amount_grams"
    ):
        k["kind_meel"] = k["child_recipe_id"] in met_meel
        koppels.setdefault(k["parent_recipe_id"], []).append(k)

    for recept_id in Recipe.objects.values_list("pk", flat=True).iterator():
        eigen_koppels = koppels.get(recept_id, [])
        uitkomst = bepaal(regels.get(recept_id, []), eigen_koppels)
        if uitkomst is None:
            continue
        wijze, per_koppel = uitkomst
        Recipe.objects.filter(pk=recept_id).update(rekenwijze=wijze)
        for k, koppelwijze in zip(eigen_koppels, per_koppel, strict=False):
            RecipeComposition.objects.filter(pk=k["pk"]).update(rekenwijze=koppelwijze)


def leeg(apps, schema_editor):
    apps.get_model("recipes", "RecipeComposition").objects.exclude(rekenwijze="").update(
        rekenwijze=""
    )
    apps.get_model("recipes", "Recipe").objects.exclude(rekenwijze="").update(rekenwijze="")


class Migration(migrations.Migration):
    dependencies = [
        ("recipes", "0043_recept_rekenwijze"),
    ]

    operations = [
        migrations.RunPython(vul, leeg),
    ]
