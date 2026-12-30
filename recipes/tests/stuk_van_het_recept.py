"""Testhulp: de motor op n stuks van het stuksgewicht dat een test op het recept zet.

Vervangt ``RecipeCalculationService.calculate`` (weg in R16f): de rekenkern leest het stuksgewicht
van het recept niet meer, maar veel motortests zetten een stuk als opzet en rekenen daarop. Die
rekenen via de facade ``calculate`` met dat getal als stuksgewicht (gedrag gelijk aan vroeger).
"""

from __future__ import annotations

from decimal import Decimal

from recipes.models import Recipe
from recipes.services.recipe_calc import CalculationResult, calculate, resolve_recipe_loss


def per_stuk(
    recipe: Recipe,
    quantity: int,
    production_loss: Decimal | None = None,
    bake_loss: Decimal | None = None,
    doel_deeg: Decimal | None = None,
) -> CalculationResult:
    """*quantity* stuks van ``recipe.final_weight`` (de opzet van de test), met het verlies van
    het recept tenzij de test het meegeeft.

    Raises:
        ValueError: de test zette geen stuksgewicht, of het recept is niet door te rekenen.
    """
    if not recipe.final_weight:
        raise ValueError(f"Recipe '{recipe.name}' has no final_weight")
    productie, bak = resolve_recipe_loss(recipe)
    return calculate(
        recipe,
        quantity,
        recipe.final_weight,
        production_loss if production_loss is not None else productie,
        bake_loss if bake_loss is not None else bak,
        doel_deeg=doel_deeg,
    )
