"""De g/kg-keuze per regel (``Recipe.eenheden["regels"]``) van ingrediëntnaam naar regel-id.

Plan één rekenweg, COMMIT_R9b1 (review Fable M7: regelsleutel = regel-id). Een naam die bij twee
regels hoort, geeft beide regels dezelfde keuze (zoals het scherm het tot nu toonde); een naam
zonder regel valt weg. De standaard van het recept blijft. Geen receptuur, geen gram verandert.

Bevroren logica (geen import uit de services). Terug: regel-id weer naar de naam van het
ingrediënt van die regel (een regel die niet meer bestaat valt weg).
"""

from django.db import migrations


def _naam(naam):
    """Zoals ``regelsleutel`` op naam vóór R9b1: zonder hoofdletters en losse spaties."""
    return " ".join(str(naam).split()).lower()


def _recepten(apps):
    Recipe = apps.get_model("recipes", "Recipe")
    for recept in Recipe.objects.exclude(eenheden={}).only("pk", "eenheden").iterator():
        ruw = recept.eenheden if isinstance(recept.eenheden, dict) else {}
        regels = ruw.get("regels")
        if isinstance(regels, dict) and regels:
            yield recept, ruw, regels


def _regels(apps, recept_id):
    RecipeIngredient = apps.get_model("recipes", "RecipeIngredient")
    return RecipeIngredient.objects.filter(recipe_id=recept_id).values_list(
        "pk", "ingredient__name"
    )


def naar_regel_id(apps, schema_editor):
    Recipe = apps.get_model("recipes", "Recipe")
    for recept, ruw, regels in _recepten(apps):
        op_naam = {_naam(k): v for k, v in regels.items()}
        nieuw = {
            str(pk): op_naam[_naam(naam)]
            for pk, naam in _regels(apps, recept.pk)
            if _naam(naam) in op_naam
        }
        Recipe.objects.filter(pk=recept.pk).update(eenheden={**ruw, "regels": nieuw})


def naar_naam(apps, schema_editor):
    Recipe = apps.get_model("recipes", "Recipe")
    for recept, ruw, regels in _recepten(apps):
        namen = {str(pk): _naam(naam) for pk, naam in _regels(apps, recept.pk)}
        oud = {namen[k]: v for k, v in regels.items() if k in namen}
        Recipe.objects.filter(pk=recept.pk).update(eenheden={**ruw, "regels": oud})


class Migration(migrations.Migration):
    dependencies = [("recipes", "0051_batch_g_vullen")]

    operations = [migrations.RunPython(naar_regel_id, naar_naam)]
