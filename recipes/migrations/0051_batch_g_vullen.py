"""Vul ``Recipe.batch_g`` met de batch die het receptscherm nu toont, en de lege rekenwijzen.

Plan één rekenweg, COMMIT_R3 (ADR-0028). Er verandert niets aan wat iemand ziet of afweegt.

- Rekenwijze: recepten met een lege rekenwijze krijgen die van de bevroren regel van 0044
  (5 dec 2026, gelijk aan ``calc/rekenwijze.bepaal`` van 8 dec), alleen als het deeg eenduidig
  is; een niet-eenduidig deeg blijft leeg en wordt geteld.
- ``batch_g``: de som van ``bereken(recept, Standaardbatch())``. De motor kan niet bevroren
  worden; daarom één live helper, ``recipes.services.calc.batch_vullen.batch_van_het_scherm``.
  Die helper blijft bestaan zolang deze migratie bestaat; R5 laat hem fail-closed weigeren als hij
  na R5 een leeg ``batch_g`` zou moeten vullen zonder het oude scherm (een verse database heeft
  geen recepten, dus dit raakt alleen oude dumps).

Per bakkerij in één blok; een fout in één recept stopt de migratie met de recept-id (fail-closed,
zoals 0045). ``final_weight`` wordt niet herschreven (R16). Terug: ``batch_g`` leeg.
"""

from importlib import import_module

from django.db import migrations, transaction

_0044 = import_module("recipes.migrations.0044_rekenwijze_vullen")


def _rekenwijze(apps, tenant_id):
    """Lege rekenwijzen van deze bakkerij vullen; geeft het aantal niet-eenduidige recepten."""
    Recipe = apps.get_model("recipes", "Recipe")
    RecipeIngredient = apps.get_model("recipes", "RecipeIngredient")
    RecipeComposition = apps.get_model("recipes", "RecipeComposition")
    leeg = list(
        Recipe.objects.filter(tenant_id=tenant_id, rekenwijze="").values_list("pk", flat=True)
    )
    if not leeg:
        return 0
    regels = {}
    for r in RecipeIngredient.objects.filter(recipe__tenant_id=tenant_id).values(
        "recipe_id", "percentage", "amount_grams", "is_flour"
    ):
        regels.setdefault(r["recipe_id"], []).append(r)
    met_meel = {rid for rid, rs in regels.items() if any(r["is_flour"] for r in rs)}
    koppels = {}
    for k in (
        RecipeComposition.objects.filter(parent_recipe_id__in=leeg)
        .order_by("display_order", "pk")
        .values("pk", "parent_recipe_id", "child_recipe_id", "role", "percentage", "amount_grams")
    ):
        k["kind_meel"] = k["child_recipe_id"] in met_meel
        koppels.setdefault(k["parent_recipe_id"], []).append(k)
    niet_eenduidig = 0
    for recept_id in leeg:
        eigen_koppels = koppels.get(recept_id, [])
        uitkomst = _0044.bepaal(regels.get(recept_id, []), eigen_koppels)
        if uitkomst is None:
            niet_eenduidig += 1
            continue
        wijze, per_koppel = uitkomst
        Recipe.objects.filter(pk=recept_id).update(rekenwijze=wijze)
        for k, koppelwijze in zip(eigen_koppels, per_koppel, strict=False):
            RecipeComposition.objects.filter(pk=k["pk"], rekenwijze="").update(
                rekenwijze=koppelwijze
            )
    return niet_eenduidig


def vul(apps, schema_editor):
    from recipes.models import Recipe as LiveRecipe
    from recipes.services.calc.batch_vullen import batch_van_het_scherm

    Tenant = apps.get_model("core", "Tenant")
    Recipe = apps.get_model("recipes", "Recipe")
    for tenant_id in Tenant.objects.order_by("pk").values_list("pk", flat=True):
        with transaction.atomic():
            niet_eenduidig = _rekenwijze(apps, tenant_id)
            gevuld = 0
            # Het live model alleen aanspreken als er iets te vullen is: een latere migratie kan
            # kolommen toevoegen die op dit moment nog niet bestaan.
            te_vullen = Recipe.objects.filter(tenant_id=tenant_id, batch_g__isnull=True).exists()
            for recept in (
                LiveRecipe.objects.filter(tenant_id=tenant_id, batch_g__isnull=True)
                .select_related("tenant")
                .order_by("pk")
                if te_vullen
                else []
            ):
                try:
                    batch = batch_van_het_scherm(recept)
                except (ValueError, ArithmeticError, RecursionError) as exc:
                    raise RuntimeError(f"batch_g vullen mislukt voor recept {recept.pk}") from exc
                if batch is not None:
                    LiveRecipe.objects.filter(pk=recept.pk).update(batch_g=batch)
                    gevuld += 1
        if gevuld or niet_eenduidig:
            print(
                f"  batch_g: bakkerij {tenant_id}: {gevuld} recepten gevuld, "
                f"{niet_eenduidig} zonder rekenwijze (niet eenduidig)"
            )


def leeg(apps, schema_editor):
    apps.get_model("recipes", "Recipe").objects.exclude(batch_g=None).update(batch_g=None)


class Migration(migrations.Migration):
    dependencies = [
        ("recipes", "0050_recept_batch_g"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(vul, leeg),
    ]
