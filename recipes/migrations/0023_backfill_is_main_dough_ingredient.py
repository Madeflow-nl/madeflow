"""Backfill is_main_dough_ingredient for voorbereiding compositions.

Voorbereidingen that appear as refs in the parent recipe's hoofddeeg
(i.e. they have a matching RecipeIngredient row in the parent with the
same name) should have is_main_dough_ingredient=True. This was missing
for recipes created before migration 0006 added the field.

Reversible: sets all backfilled rows back to False.
"""

from __future__ import annotations

from django.db import migrations


def backfill_is_main_dough(apps, schema_editor):
    """Set is_main_dough_ingredient=True on voorbereiding compositions
    whose child recipe name appears as an ingredient in the parent."""
    RecipeComposition = apps.get_model("recipes", "RecipeComposition")
    RecipeIngredient = apps.get_model("recipes", "RecipeIngredient")

    comps = RecipeComposition.objects.filter(
        role="voorbereiding",
        is_main_dough_ingredient=False,
    ).select_related("parent_recipe", "child_recipe")

    updated = 0
    for comp in comps:
        # Check if the parent recipe has an ingredient with the same name
        # as the child recipe. This means the voorbereiding appears as a
        # ref row in the hoofddeeg.
        has_ref = RecipeIngredient.objects.filter(
            recipe=comp.parent_recipe,
            ingredient__name=comp.child_recipe.name,
        ).exists()
        if has_ref:
            comp.is_main_dough_ingredient = True
            comp.save(update_fields=["is_main_dough_ingredient"])
            updated += 1

    if updated:
        print(f"  Backfilled is_main_dough_ingredient on {updated} compositions")


def reverse_backfill(apps, schema_editor):
    """Reverse: set all voorbereiding compositions back to False."""
    RecipeComposition = apps.get_model("recipes", "RecipeComposition")
    RecipeComposition.objects.filter(
        role="voorbereiding",
        is_main_dough_ingredient=True,
    ).update(is_main_dough_ingredient=False)


class Migration(migrations.Migration):
    dependencies = [
        ("recipes", "0022_ingredient_fibre"),
    ]

    operations = [
        migrations.RunPython(backfill_is_main_dough, reverse_backfill),
    ]
