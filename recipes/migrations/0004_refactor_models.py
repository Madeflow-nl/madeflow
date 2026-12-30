"""
Migration: Replace RecipeBlock model with RecipeIngredient and RecipeComposition.

This migration:
1. Adds prep_time_hours to Recipe
2. Removes base_recipe from Recipe
3. Creates RecipeIngredient model (replaces RecipeBlockIngredient)
4. Creates RecipeComposition model (new)
5. Deletes RecipeBlockIngredient
6. Deletes RecipeBlock
"""

from __future__ import annotations

from decimal import Decimal

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("recipes", "0003_seed_recipes"),
    ]

    operations = [
        # Step 1: Add prep_time_hours to Recipe
        migrations.AddField(
            model_name="recipe",
            name="prep_time_hours",
            field=models.IntegerField(
                blank=True,
                help_text="Preparation time in hours (e.g., 16 hours ahead)",
                null=True,
            ),
        ),
        # Step 2: Create new RecipeIngredient model
        migrations.CreateModel(
            name="RecipeIngredient",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "percentage",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        help_text="Baker's percentage",
                        max_digits=7,
                        null=True,
                    ),
                ),
                (
                    "amount_grams",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        help_text="Fixed amount in grams",
                        max_digits=10,
                        null=True,
                    ),
                ),
                (
                    "input_mode",
                    models.CharField(
                        choices=[("pct", "Percentage"), ("gram", "Gram")],
                        default="pct",
                        max_length=10,
                    ),
                ),
                (
                    "is_flour",
                    models.BooleanField(
                        default=False,
                        help_text="Whether this counts as flour for baker's percentage (100% reference)",
                    ),
                ),
                ("display_order", models.IntegerField(default=0)),
                (
                    "ingredient",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="recipe_usages",
                        to="recipes.ingredient",
                    ),
                ),
                (
                    "recipe",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="recipe_ingredients",
                        to="recipes.recipe",
                    ),
                ),
            ],
            options={
                "ordering": ["display_order"],
            },
        ),
        # Step 3: Create new RecipeComposition model
        migrations.CreateModel(
            name="RecipeComposition",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "role",
                    models.CharField(
                        choices=[
                            ("voorbereiding", "Voorbereiding"),
                            ("hoofddeeg", "Hoofddeeg"),
                            ("afwerking", "Afwerking"),
                        ],
                        default="hoofddeeg",
                        max_length=20,
                    ),
                ),
                ("display_order", models.IntegerField(default=0)),
                (
                    "child_recipe",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="used_in",
                        to="recipes.recipe",
                    ),
                ),
                (
                    "parent_recipe",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="components",
                        to="recipes.recipe",
                    ),
                ),
            ],
            options={
                "ordering": ["display_order"],
            },
        ),
        # Step 4: Add indexes to new models
        migrations.AddIndex(
            model_name="recipeingredient",
            index=models.Index(
                fields=["recipe", "display_order"],
                name="recipes_rec_recipe__c838bd_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="recipecomposition",
            index=models.Index(
                fields=["parent_recipe", "display_order"],
                name="recipes_rec_parent__38bf8e_idx",
            ),
        ),
        # Step 5: Add unique_together constraint to RecipeComposition
        migrations.AlterUniqueTogether(
            name="recipecomposition",
            unique_together={("parent_recipe", "child_recipe")},
        ),
        # Step 6: Remove base_recipe from Recipe
        migrations.RemoveField(
            model_name="recipe",
            name="base_recipe",
        ),
        # Step 7: Delete old models (order matters: first the FK, then the model)
        migrations.DeleteModel(
            name="RecipeBlockIngredient",
        ),
        migrations.DeleteModel(
            name="RecipeBlock",
        ),
    ]
