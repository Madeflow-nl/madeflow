"""Shared helpers for recipe CRUD views (create/update).

Parsing helpers used by create_view, update_view and the new structure-update
view. Geen views, geen business logic — puur payload-adapters.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    NewRecipeData,
)


def _to_decimal(value: str | Decimal | int | float | None) -> Decimal | None:
    """Coerce to Decimal. Handles Decimal (from serializer) and str (from nested dict).

    Nested new_recipe data bypasses the serializer (DictField), so ingredients
    inside a new_recipe still arrive as raw strings. This helper keeps
    _parse_ingredients usable for both validated and unvalidated inputs.
    """
    if not value and value != 0:
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _parse_ingredients(ingredients_data: list[dict[str, Any]]) -> list[IngredientInput]:
    """Parse ingredient data into IngredientInput objects."""
    inputs = []
    for idx, ing in enumerate(ingredients_data):
        ing_name = ing.get("ingredient_name", "").strip()
        if not ing_name:
            continue

        # is_flour: None = auto-detect from category, True/False = explicit override
        is_flour_value = ing.get("is_flour")

        inputs.append(
            IngredientInput(
                ingredient_name=ing_name,
                percentage=_to_decimal(ing.get("percentage")),
                amount_grams=_to_decimal(ing.get("amount_grams")),
                input_mode=ing.get("input_mode", "pct"),
                is_flour=is_flour_value if is_flour_value is not None else None,
                is_weekwater=bool(ing.get("is_weekwater", False)),
                display_order=ing.get("display_order", idx),
            )
        )
    return inputs


def _parse_components(components_data: list[dict[str, Any]]) -> list[ComponentInput]:
    """Parse component data into ComponentInput objects."""
    component_inputs = []

    for comp in components_data:
        child_recipe_id = comp.get("child_recipe_id")
        new_recipe_data = comp.get("new_recipe")
        role = comp.get("role", "voorbereiding")
        display_order = comp.get("display_order", 0)
        is_main_dough_ingredient = comp.get("is_main_dough_ingredient")
        amount_grams = _to_decimal(comp.get("amount_grams"))
        percentage = _to_decimal(comp.get("percentage"))
        getypt = comp.get("gewicht_getypt")

        if child_recipe_id is not None:
            component_inputs.append(
                ComponentInput(
                    child_recipe_id=child_recipe_id,
                    role=role,
                    is_main_dough_ingredient=is_main_dough_ingredient,
                    display_order=display_order,
                    amount_grams=amount_grams,
                    percentage=percentage,
                    gewicht_getypt=getypt if isinstance(getypt, bool) else None,
                )
            )
        elif new_recipe_data:
            new_name = new_recipe_data.get("name", "").strip()
            new_ingredients = _parse_ingredients(new_recipe_data.get("ingredients", []))
            new_prep_time = new_recipe_data.get("prep_time_hours")
            new_components = None
            if new_recipe_data.get("components"):
                new_components = _parse_components(new_recipe_data["components"])

            new_prep_steps = new_recipe_data.get("preparation_steps")
            component_inputs.append(
                ComponentInput(
                    new_recipe_data=NewRecipeData(
                        name=new_name,
                        ingredients=new_ingredients,
                        prep_time_hours=new_prep_time,
                        components=new_components,
                        preparation_steps=new_prep_steps,
                    ),
                    role=role,
                    is_main_dough_ingredient=is_main_dough_ingredient,
                    display_order=display_order,
                    amount_grams=amount_grams,
                    percentage=percentage,
                )
            )

    return component_inputs
