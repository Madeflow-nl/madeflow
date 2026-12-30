"""
Data migration: Set is_main_dough_ingredient on Roggedesem in Liberté.

Changes:
1. Roggedesem composition in Liberté gets is_main_dough_ingredient=True

Note: The structure stays the same (Liberté Hoofddeeg remains as child recipe).
The is_main_dough_ingredient flag is for display purposes only - it doesn't
affect calculations.
"""

from __future__ import annotations

from django.db import migrations


def set_is_main_dough_ingredient(apps, schema_editor) -> None:
    """Set is_main_dough_ingredient=True on Roggedesem composition in Liberté."""
    Tenant = apps.get_model("core", "Tenant")
    Recipe = apps.get_model("recipes", "Recipe")
    RecipeComposition = apps.get_model("recipes", "RecipeComposition")

    for tenant in Tenant.objects.all():
        try:
            liberte = Recipe.objects.get(tenant=tenant, name="Liberté")
            roggedesem = Recipe.objects.get(tenant=tenant, name="Roggedesem")
        except Recipe.DoesNotExist:
            continue

        # Set is_main_dough_ingredient=True on Roggedesem composition
        RecipeComposition.objects.filter(
            parent_recipe=liberte,
            child_recipe=roggedesem,
        ).update(is_main_dough_ingredient=True)


def reverse_set_is_main_dough_ingredient(apps, schema_editor) -> None:
    """Reverse: reset is_main_dough_ingredient to False."""
    Tenant = apps.get_model("core", "Tenant")
    Recipe = apps.get_model("recipes", "Recipe")
    RecipeComposition = apps.get_model("recipes", "RecipeComposition")

    for tenant in Tenant.objects.all():
        try:
            liberte = Recipe.objects.get(tenant=tenant, name="Liberté")
            roggedesem = Recipe.objects.get(tenant=tenant, name="Roggedesem")
        except Recipe.DoesNotExist:
            continue

        RecipeComposition.objects.filter(
            parent_recipe=liberte,
            child_recipe=roggedesem,
        ).update(is_main_dough_ingredient=False)


class Migration(migrations.Migration):
    dependencies = [
        ("recipes", "0006_add_is_main_dough_ingredient"),
    ]

    operations = [
        migrations.RunPython(set_is_main_dough_ingredient, reverse_set_is_main_dough_ingredient),
    ]
