"""Het doeldeeg van een recept: hoeveel gram deeg "de batch" is.

Eén bron voor alles wat aan de serverkant de batch van een recept nodig heeft (kostprijs per
batch, de versiemeting, de rekencontrole, het detail-antwoord), zodat ze dezelfde batch tonen als
het receptscherm. Productie, bereiding en massabalans rekenen met productgewicht en gevraagd
aantal en gebruiken dit niet.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from recipes.models import Recipe


def doeldeeg(recipe: Recipe) -> Decimal | None:
    """De batch in grammen deeg: aantal x stuksgewicht x verlies, anders None.

    Er is geen kuip meer (PLAN_RECEPT_STUK_OF_BATCH, besluit 1c): wie een vaste hoeveelheid deeg
    maakt, rekent per batch; daar volgt het stuksgewicht uit de getypte grammen en het aantal.
    """
    # audit: geen gebruikersactie - alleen lezen
    from recipes.services.calc.verlies import verliesfactor
    from recipes.services.recipe_calc import resolve_recipe_loss

    if not recipe.final_weight:
        return None
    productieverlies, bakverlies = resolve_recipe_loss(recipe)
    factor = verliesfactor(productieverlies, bakverlies)
    return (Decimal(recipe.default_quantity or 1) * recipe.final_weight * factor).quantize(
        Decimal("0.01")
    )


def variant_met_eigen_regels(recipe: Recipe) -> bool:
    """Is dit een variant op een basisdeeg (het basisdeeg is de rest) met eigen regels of een
    ander koppel? Daar wordt een nieuw recept niet stil per batch: scherm en productie bouwen hun
    invoer voor de rekenmotor daar nog verschillend op (zes koude blikken, 5 dec 2026).
    """
    # audit: geen gebruikersactie - alleen lezen
    from recipes.constants import ComponentRole
    from recipes.models import RecipeComposition

    koppels = list(
        RecipeComposition.objects.filter(parent_recipe=recipe).values_list("role", flat=True)
    )
    if ComponentRole.BASISDEEG not in koppels:
        return False
    return len(koppels) > 1 or recipe.recipe_ingredients.exists()
