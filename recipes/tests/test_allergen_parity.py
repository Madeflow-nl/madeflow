"""Parity-bewaker: editor-pad (engine) == etiket-pad (DB) voor allergenen.

Er zijn twee onafhankelijke allergeen-aggregatoren voor hetzelfde EU 1169/2011-veld:

- Pad A (etiket): ``recipes.services.recipe_allergens.aggregate_recipe_allergens``
  recurst over de Django-modellen (``recipe.recipe_ingredients`` + ``recipe.components``)
  en voedt de webshop-etiketten via product-sync.
- Pad B (editor): ``recipes.services.calc.integrations._aggregate_allergens`` loopt de
  payload-boom (``build_payload_from_recipe`` -> ``compute_full_result``) en voedt de
  live editor/sheet die de bakker ziet.

Vandaag geven beide hetzelfde resultaat. Er is alleen geen test die dat vastpint, dus
onderhoud-drift op een van beide kan stil tot een verkeerd etiket leiden. Deze test pint
de twee paden aan elkaar: op representatieve recepten (plat, 1-diep genest, 2-diep genest)
moeten de allergeen-codes EN de missing-set identiek zijn. Drift faalt hier in CI voordat
het op een etiket belandt.

Wijzig je een van beide aggregatoren: draai deze test (zie de comment-verwijzing boven
beide functies).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole, IngredientCategory
from recipes.models import Ingredient, Recipe, RecipeComposition
from recipes.services.calc.errors import CalculationError
from recipes.services.calc.integrations import compute_full_result
from recipes.services.calc.payload_io import build_payload_from_recipe
from recipes.services.calc.types import AllergenReport
from recipes.services.recipe_allergens import aggregate_recipe_allergens
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    create_recipe,
    create_recipe_with_components,
)


def _codes(allergens: dict[str, Any] | AllergenReport) -> set[str]:
    """Haal de allergeen-codes als ``set[str]`` uit beide output-vormen.

    Pad A levert een dict (``{"allergens": [{"code": ...}, ...]}``), Pad B een
    ``AllergenReport`` (``.allergens`` = tuple van ``AllergenEntry`` met ``.code``).
    """
    if isinstance(allergens, AllergenReport):
        return {entry.code for entry in allergens.allergens}
    return {entry["code"] for entry in allergens["allergens"]}


def _missing(allergens: dict[str, Any] | AllergenReport) -> set[str]:
    """Haal de missing-namen als ``set[str]`` uit beide output-vormen."""
    if isinstance(allergens, AllergenReport):
        return set(allergens.missing)
    return set(allergens["missing"])


class AllergenParityTests(MadeFlowTestCase):
    """Pad A (etiket, DB) en Pad B (editor, payload) moeten identiek aggregeren."""

    def setUp(self) -> None:
        super().setUp()
        # Pre-create de ingredienten met exacte allergeen-data. Cruciaal: de
        # create-service vult allergenen automatisch (suggest_allergens_for_name)
        # voor NIEUW aangemaakte ingredienten. Door ze vooraf aan te maken vindt
        # get_or_create ze (created=False) en blijft de data deterministisch.
        self.tarwebloem = Ingredient.objects.create(
            tenant=self.tenant,
            name="PT-Tarwebloem",
            category=IngredientCategory.BLOEM,
            allergens=["gluten"],
        )
        self.melk = Ingredient.objects.create(
            tenant=self.tenant,
            name="PT-Melk",
            category=IngredientCategory.VLOEISTOF,
            allergens=["milk"],
        )
        self.zout = Ingredient.objects.create(
            tenant=self.tenant,
            name="PT-Zout",
            category=IngredientCategory.OVERIG,
            allergens=[],
            allergen_free=True,
        )
        self.mystery = Ingredient.objects.create(
            tenant=self.tenant,
            name="PT-Mystery",
            category=IngredientCategory.OVERIG,
            allergens=[],
            allergen_free=False,
        )

    # -- helpers ----------------------------------------------------------

    def _path_a(self, recipe: Recipe) -> dict[str, Any]:
        """Pad A: etiket-aggregatie rechtstreeks op het Django-model."""
        return aggregate_recipe_allergens(recipe)

    def _path_b(self, recipe: Recipe) -> AllergenReport:
        """Pad B: editor-aggregatie via de payload-engine."""
        payload = build_payload_from_recipe(recipe, quantity=1, piece_weight=Decimal("100"))
        return compute_full_result(payload).allergens

    def _assert_parity(self, recipe: Recipe) -> tuple[set[str], set[str]]:
        """Assert dat beide paden gelijke codes + missing geven; geeft ze terug."""
        a = self._path_a(recipe)
        b = self._path_b(recipe)
        self.assertEqual(_codes(a), _codes(b), f"codes lopen uiteen voor {recipe.name}")
        self.assertEqual(_missing(a), _missing(b), f"missing loopt uiteen voor {recipe.name}")
        return _codes(a), _missing(a)

    # -- recept-bouwers ---------------------------------------------------

    def _flat_recipe(self) -> Recipe:
        """(a) plat recept: gluten + melk + een allergen_free + een missing."""
        return create_recipe(
            tenant=self.tenant,
            name="PT-Plat",
            ingredients=[
                IngredientInput(
                    ingredient_name=self.tarwebloem.name,
                    percentage=Decimal("100"),
                    is_flour=True,
                    display_order=0,
                ),
                IngredientInput(
                    ingredient_name=self.melk.name,
                    percentage=Decimal("20"),
                    is_flour=False,
                    display_order=1,
                ),
                IngredientInput(
                    ingredient_name=self.zout.name,
                    percentage=Decimal("2"),
                    is_flour=False,
                    display_order=2,
                ),
                IngredientInput(
                    ingredient_name=self.mystery.name,
                    percentage=Decimal("5"),
                    is_flour=False,
                    display_order=3,
                ),
            ],
        )

    def _nested_recipe(self) -> Recipe:
        """(b) 1-diep: parent wrapt een child dat de allergenen binnenbrengt."""
        child = create_recipe(
            tenant=self.tenant,
            name="PT-Voordeeg",
            ingredients=[
                IngredientInput(
                    ingredient_name=self.tarwebloem.name,
                    percentage=Decimal("100"),
                    is_flour=True,
                    display_order=0,
                ),
                IngredientInput(
                    ingredient_name=self.melk.name,
                    percentage=Decimal("10"),
                    is_flour=False,
                    display_order=1,
                ),
            ],
        )
        return create_recipe_with_components(
            tenant=self.tenant,
            name="PT-Brood-Genest",
            ingredients=None,
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role=ComponentRole.VOORBEREIDING,
                    # Een ouder zonder eigen meel: het subrecept in gram, anders weigert aanmaken een
                    # deeg met percentages zonder meel (productowner 9 dec "1a").
                    amount_grams=Decimal("500"),
                    display_order=0,
                ),
            ],
        )

    def _two_deep_recipe(self) -> Recipe:
        """(c) 2-diep: parent -> child -> grandchild, allergenen op twee dieptes."""
        grandchild = create_recipe(
            tenant=self.tenant,
            name="PT-Desem",
            ingredients=[
                IngredientInput(
                    ingredient_name=self.tarwebloem.name,
                    percentage=Decimal("100"),
                    is_flour=True,
                    display_order=0,
                ),
            ],
        )
        child = create_recipe_with_components(
            tenant=self.tenant,
            name="PT-Voordeeg2",
            ingredients=[
                # Zonder eigen meel: in gram (een deeg met percentages zonder meel weigert
                # aanmaken sinds 9 dec, de productowner "1a").
                IngredientInput(
                    ingredient_name=self.melk.name,
                    amount_grams=Decimal("50"),
                    is_flour=False,
                    display_order=0,
                ),
            ],
            components=[
                ComponentInput(
                    child_recipe_id=grandchild.id,
                    role=ComponentRole.VOORBEREIDING,
                    amount_grams=Decimal("500"),
                    display_order=0,
                ),
            ],
        )
        return create_recipe_with_components(
            tenant=self.tenant,
            name="PT-Brood-2diep",
            ingredients=None,
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role=ComponentRole.VOORBEREIDING,
                    amount_grams=Decimal("500"),
                    display_order=0,
                ),
            ],
        )

    # -- tests ------------------------------------------------------------

    def test_parity_across_recipe_shapes(self) -> None:
        """Pad A == Pad B (codes + missing) op plat, 1-diep en 2-diep, plus niet-vacuous."""
        flat = self._flat_recipe()
        nested = self._nested_recipe()
        two_deep = self._two_deep_recipe()

        flat_codes, flat_missing = self._assert_parity(flat)
        nested_codes, nested_missing = self._assert_parity(nested)
        deep_codes, deep_missing = self._assert_parity(two_deep)

        # Inhoudelijke verankering: de bewaker mag niet meebewegen met een
        # toevallige refactor van de testdata zonder dat het opvalt.
        self.assertEqual(flat_codes, {"gluten", "milk"})
        self.assertEqual(flat_missing, {"PT-Mystery"})
        self.assertEqual(nested_codes, {"gluten", "milk"})
        self.assertEqual(deep_codes, {"gluten", "milk"})

        # Niet-vacuous: de bewaker mag niet vacuum-slagen op "allebei leeg".
        all_codes = [flat_codes, nested_codes, deep_codes]
        all_missing = [flat_missing, nested_missing, deep_missing]
        self.assertTrue(
            any(codes for codes in all_codes),
            "geen enkel recept levert allergenen op - test oefent niets",
        )
        self.assertTrue(
            any(missing for missing in all_missing),
            "geen enkel recept levert een missing-ingredient op - test oefent niets",
        )

    def test_cyclic_recipe_fails_loud_in_editor_path(self) -> None:
        """Circulair recept (A -> B -> A): Pad B faalt luid; Pad A krijgt dit niet (geen guard)."""
        recipe_a = create_recipe(
            tenant=self.tenant,
            name="PT-Cyclus-A",
            ingredients=[
                IngredientInput(
                    ingredient_name=self.tarwebloem.name,
                    percentage=Decimal("100"),
                    is_flour=True,
                    display_order=0,
                ),
            ],
        )
        recipe_b = create_recipe(
            tenant=self.tenant,
            name="PT-Cyclus-B",
            ingredients=[
                IngredientInput(
                    ingredient_name=self.tarwebloem.name,
                    percentage=Decimal("100"),
                    is_flour=True,
                    display_order=0,
                ),
            ],
        )
        # Bewust de circular-ref-guard van de create-service omzeilen om de
        # faalmodus-fixture te bouwen: A -> B -> A.
        RecipeComposition.objects.create(
            parent_recipe=recipe_a,
            child_recipe=recipe_b,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("50"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=recipe_b,
            child_recipe=recipe_a,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("50"),
            display_order=0,
        )

        with self.assertRaises((CalculationError, ValueError)):
            build_payload_from_recipe(recipe_a, quantity=1, piece_weight=Decimal("100"))
