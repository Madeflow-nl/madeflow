"""Shared test helpers for recipes.services.calc tests.

Provides builders for IngredientPayload, ComponentPayload, RecipePayload
with sensible defaults, so tests can focus on the relevant fields.
"""

from __future__ import annotations

from decimal import Decimal

from recipes.services.calc.types import (
    ComponentPayload,
    ComponentResult,
    IngredientPayload,
    RecipePayload,
)


def make_ingredient(
    name: str,
    *,
    ingredient_id: int = 1,
    pct: str | None = None,
    grams: str | None = None,
    is_flour: bool = False,
    category: str = "overig",
    allergens: tuple[str, ...] = (),
) -> IngredientPayload:
    return IngredientPayload(
        ingredient_id=ingredient_id,
        name=name,
        percentage=Decimal(pct) if pct else None,
        amount_grams=Decimal(grams) if grams else None,
        is_flour=is_flour,
        category=category,
        allergens=allergens,
        allergen_free=not allergens,
    )


def make_component(
    name: str,
    role: str,
    *,
    recipe_id: int = 100,
    pct: str | None = None,
    grams: str | None = None,
    prep_time_hours: int | None = None,
    ingredients: tuple[IngredientPayload, ...] = (),
    children: tuple[ComponentPayload, ...] = (),
) -> ComponentPayload:
    return ComponentPayload(
        recipe_id=recipe_id,
        recipe_name=name,
        role=role,
        percentage=Decimal(pct) if pct else None,
        amount_grams=Decimal(grams) if grams else None,
        prep_time_hours=prep_time_hours,
        ingredients=ingredients,
        children=children,
    )


def make_payload(
    *,
    recipe_id: int = 1,
    name: str = "Test",
    quantity: int = 1,
    piece_weight: str = "1000",
    production_loss: str = "0",
    bake_loss: str = "0",
    ingredients: tuple[IngredientPayload, ...] = (),
    components: tuple[ComponentPayload, ...] = (),
) -> RecipePayload:
    return RecipePayload(
        recipe_id=recipe_id,
        recipe_name=name,
        tenant_slug="test",
        quantity=quantity,
        piece_weight=Decimal(piece_weight),
        production_loss=Decimal(production_loss),
        bake_loss=Decimal(bake_loss),
        ingredients=ingredients,
        components=components,
    )


def grams_by_name(results: tuple[ComponentResult, ...], idx: int = 0) -> dict[str, Decimal]:
    """Map ingredient_name to grams for a component at index."""
    return {r.ingredient_name: r.grams for r in results[idx].ingredients}
