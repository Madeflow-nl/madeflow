"""
Migration: Add is_main_dough_ingredient to RecipeComposition and update role choices.

This migration:
1. Adds is_main_dough_ingredient BooleanField to RecipeComposition
2. Converts existing role='hoofddeeg' to role='overig'
3. Updates role field choices to remove 'hoofddeeg' and add 'overig'
"""

from __future__ import annotations

from django.db import migrations, models


def convert_hoofddeeg_to_overig(apps, schema_editor) -> None:
    """Convert all role='hoofddeeg' to role='overig'."""
    RecipeComposition = apps.get_model("recipes", "RecipeComposition")
    RecipeComposition.objects.filter(role="hoofddeeg").update(role="overig")


def reverse_convert(apps, schema_editor) -> None:
    """Reverse: convert role='overig' back to role='hoofddeeg'."""
    RecipeComposition = apps.get_model("recipes", "RecipeComposition")
    RecipeComposition.objects.filter(role="overig").update(role="hoofddeeg")


class Migration(migrations.Migration):
    dependencies = [
        ("recipes", "0005_seed_recipes"),
    ]

    operations = [
        # Step 1: Add is_main_dough_ingredient field
        migrations.AddField(
            model_name="recipecomposition",
            name="is_main_dough_ingredient",
            field=models.BooleanField(
                default=False,
                help_text="Als True: dit recept verschijnt ook als ingrediënt-regel in het hoofddeeg op de bereidingskaart.",
            ),
        ),
        # Step 2: Convert hoofddeeg to overig before changing choices
        migrations.RunPython(convert_hoofddeeg_to_overig, reverse_convert),
        # Step 3: Update role field with new choices
        migrations.AlterField(
            model_name="recipecomposition",
            name="role",
            field=models.CharField(
                choices=[
                    ("voorbereiding", "Voorbereiding"),
                    ("afwerking", "Afwerking"),
                    ("overig", "Overig"),
                ],
                default="voorbereiding",
                max_length=20,
            ),
        ),
    ]
