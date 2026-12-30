"""Harnas: de structuur-opslag schrijft alleen het verschil (ADR-0027).

Per receptvorm: stuur de service exact de opgeslagen regels en koppels terug. Dan mag geen
rij veranderen en houdt elke rij zijn primaire sleutel. De service leidt dan ook niets af
(`structuur_ongewijzigd`): tot 5 dec vulde hij bij een regel of koppeling met alleen grammen
een percentage in, ook als niemand iets wijzigde. Dit is de serverhelft van "opslaan
zonder wijziging verandert niets"; wat het scherm zelf nog verbouwt meet het schermharnas.
"""

from __future__ import annotations

from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe, RecipeComposition
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.tests.harnas.hulp import productie, staat, verwacht_rood
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen


def _terugsturen(recept: Recipe) -> dict[str, Any]:
    """De invoer voor de service die exact de opgeslagen stand beschrijft."""
    regels = [
        IngredientInput(
            ingredient_name=ri.ingredient.name,
            percentage=ri.percentage,
            amount_grams=ri.amount_grams,
            input_mode=ri.input_mode,
            is_flour=ri.is_flour,
            is_weekwater=ri.is_weekwater,
            display_order=ri.display_order,
        )
        for ri in recept.recipe_ingredients.select_related("ingredient").order_by(
            "display_order", "pk"
        )
    ]
    koppels = [
        ComponentInput(
            child_recipe_id=c.child_recipe_id,
            role=c.role,
            is_main_dough_ingredient=c.is_main_dough_ingredient,
            display_order=c.display_order,
            amount_grams=c.amount_grams,
            percentage=c.percentage,
        )
        for c in RecipeComposition.objects.filter(parent_recipe=recept).order_by(
            "display_order", "pk"
        )
    ]
    return {"ingredient_inputs": regels, "component_inputs": koppels}


class HarnasOpslagTests(MadeFlowTestCase):
    def test_terugsturen_wat_er_staat_verandert_geen_rij(self) -> None:
        recepten = {**bouw_vormen(self.tenant), **bouw_internet(self.tenant)}
        rood: set[str] = set()
        for naam, recept in recepten.items():
            voor, weegt_voor = staat(recept), productie(recept)
            update_recipe_structure(
                recipe=recept,
                tenant=self.tenant,
                name=recept.name,
                input_mode=recept.input_mode,
                loaded_updated_at=recept.updated_at,
                actor=self.user,
                **_terugsturen(recept),
            )
            if staat(recept) != voor or productie(recept) != weegt_voor:
                rood.add(naam)
        lijst = verwacht_rood("opslag")
        self.assertEqual(sorted(rood - lijst), [], "rood buiten verwacht_rood.txt")
        self.assertEqual(sorted(lijst - rood), [], "groen geworden: haal van de lijst")
