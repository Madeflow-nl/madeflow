"""Export all recipes, ingredients, and categories from a tenant to JSON.

Usage:
    python manage.py export_recipes --tenant-id 1
    python manage.py export_recipes --tenant-id 1 --output /tmp/recipes.json
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand

from core.models import Tenant
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeCategory,
)
from recipes.services.calc.bereken import grammen_per_regel
from recipes.services.getal_tonen import gram_tonen, procent_tonen


class _DecimalEncoder(json.JSONEncoder):
    def default(self, o):  # type: ignore[no-untyped-def]
        if isinstance(o, Decimal):
            return str(o)
        return super().default(o)


class Command(BaseCommand):
    help = "Export recipes, ingredients, and categories from a tenant to JSON."

    def add_arguments(self, parser):  # type: ignore[no-untyped-def]
        parser.add_argument("--tenant-id", type=int, required=True)
        parser.add_argument(
            "--output",
            type=str,
            default="",
            help="Output file path (default: stdout)",
        )

    def handle(self, *args, **options):  # type: ignore[no-untyped-def]
        tenant = Tenant.objects.get(pk=options["tenant_id"])

        # Categories
        categories = []
        for cat in RecipeCategory.objects.filter(tenant=tenant).order_by("display_order"):
            categories.append(
                {
                    "name": cat.name,
                    "color": cat.color,
                    "display_order": cat.display_order,
                }
            )

        # Ingredients
        ingredients = []
        for ing in Ingredient.objects.filter(tenant=tenant).order_by("sort_order", "name"):
            ingredients.append(
                {
                    "name": ing.name,
                    "category": ing.category,
                    "unit": ing.unit,
                    "cost_per_kg": ing.cost_per_kg,
                    "allergens": ing.allergens or [],
                    "allergen_free": ing.allergen_free,
                    "energy_kj": ing.energy_kj,
                    "fat": ing.fat,
                    "saturated_fat": ing.saturated_fat,
                    "carbohydrates": ing.carbohydrates,
                    "sugars": ing.sugars,
                    "protein": ing.protein,
                    "salt": ing.salt,
                    "sort_order": ing.sort_order,
                }
            )

        # Recipes (ordered so sub-recipes come before parents)
        recipes = []
        for recipe in Recipe.objects.filter(tenant=tenant).order_by("pk"):
            recipe_data: dict[str, Any] = {
                "name": recipe.name,
                "category": recipe.category.name if recipe.category else None,
                "prep_time_hours": recipe.prep_time_hours,
                # De batch en het aantal, niet het stuksgewicht van het recept (R16g).
                "batch_g": gram_tonen(recipe.batch_g),
                "default_quantity": recipe.default_quantity,
                "production_loss": recipe.production_loss,
                "bake_loss": recipe.bake_loss,
                "notes": recipe.notes,
                "input_mode": recipe.input_mode,
                "is_active": recipe.is_active,
                "ingredients": [],
                "components": [],
                "steps": [],
            }

            # Naast de opgeslagen gram de berekende (ADR-0028); additief.
            berekend = grammen_per_regel(recipe)
            for ri in recipe.recipe_ingredients.order_by("display_order"):
                recipe_data["ingredients"].append(
                    {
                        "ingredient_name": ri.ingredient.name,
                        "percentage": procent_tonen(ri.percentage),
                        "amount_grams": gram_tonen(ri.amount_grams),
                        "gram_berekend": berekend.get(ri.pk),
                        "input_mode": ri.input_mode,
                        "is_flour": ri.is_flour,
                        "display_order": ri.display_order,
                    }
                )

            for comp in recipe.components.order_by("display_order"):
                recipe_data["components"].append(
                    {
                        "child_recipe_name": comp.child_recipe.name,
                        "role": comp.role,
                        "is_main_dough_ingredient": comp.is_main_dough_ingredient,
                        "amount_grams": gram_tonen(comp.amount_grams),
                        "percentage": procent_tonen(comp.percentage),
                        "display_order": comp.display_order,
                    }
                )

            for step in recipe.preparation_steps.order_by("display_order"):
                recipe_data["steps"].append(
                    {
                        "instruction": step.instruction,
                        "duration_minutes": step.duration_minutes,
                        "temperature": step.temperature,
                        "display_order": step.display_order,
                    }
                )

            recipes.append(recipe_data)

        data = {
            "_meta": {
                "tenant": tenant.name,
                "tenant_id": tenant.pk,
                "recipe_count": len(recipes),
                "ingredient_count": len(ingredients),
                "category_count": len(categories),
            },
            "categories": categories,
            "ingredients": ingredients,
            "recipes": recipes,
        }

        output = json.dumps(data, indent=2, ensure_ascii=False, cls=_DecimalEncoder)

        if options["output"]:
            with open(options["output"], "w") as f:
                f.write(output)
            self.stdout.write(
                f"Geexporteerd: {len(recipes)} recepten, "
                f"{len(ingredients)} ingredienten, "
                f"{len(categories)} categorieen -> {options['output']}"
            )
        else:
            sys.stdout.write(output)
