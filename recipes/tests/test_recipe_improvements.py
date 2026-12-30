"""
Tests voor recepturen module verbeteringen (items 1-3).

Test-first: deze tests beschrijven het GEWENSTE gedrag.
- Item 1: allergen_free ingredienten mogen niet als "missing" tellen
- Item 2: template extractie (geen Python tests nodig, puur structureel)
- Item 3: detail API moet hydration + ingredient_declaration retourneren
          (ongeacht of dat via calculate() of via percentages gaat)
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import (
    Ingredient,
    PreparationStep,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.recipe_calc import aggregate_recipe_allergens


class _RecipeTestMixin:
    """Helpers voor het aanmaken van test fixtures."""

    _uid = 0

    def _ing(self, name: str, category: str = "overig", **kwargs: Any) -> Ingredient:
        _RecipeTestMixin._uid += 1
        unique_name = f"{name}_{_RecipeTestMixin._uid}"
        return Ingredient.objects.create(
            tenant=self.tenant, name=unique_name, category=category, **kwargs  # type: ignore[attr-defined]
        )

    def _recipe(self, name: str, **kwargs: Any) -> Recipe:
        return Recipe.objects.create(
            tenant=self.tenant, name=name, **kwargs  # type: ignore[attr-defined]
        )

    def _ri(
        self,
        recipe: Recipe,
        ingredient: Ingredient,
        pct: Decimal,
        is_flour: bool = False,
        order: int = 0,
    ) -> RecipeIngredient:
        return RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=ingredient,
            percentage=pct,
            is_flour=is_flour,
            display_order=order,
        )


# =====================================================================
# Item 1: allergen_free moet "missing" uitsluiten
# =====================================================================


class AllergenFreeNotMissingTest(_RecipeTestMixin, MadeFlowTestCase):
    """aggregate_recipe_allergens() moet allergen_free ingredienten overslaan."""

    def setUp(self) -> None:
        super().setUp()
        self.tarwe = self._ing("Tarwebloem", "bloem", allergens=["gluten"])
        self.water = self._ing("Water", "vloeistof", allergen_free=True)
        self.zout = self._ing("Zout", "zout")  # geen allergens, niet allergen_free

        self.recipe = self._recipe("Testbrood", final_weight=Decimal("800"))
        self._ri(self.recipe, self.tarwe, Decimal("100"), is_flour=True, order=0)
        self._ri(self.recipe, self.water, Decimal("65"), order=1)
        self._ri(self.recipe, self.zout, Decimal("2"), order=2)

    def test_allergen_free_not_in_missing(self) -> None:
        """Water (allergen_free=True) mag NIET in de missing lijst staan."""
        result = aggregate_recipe_allergens(self.recipe)
        self.assertNotIn(self.water.name, result["missing"])

    def test_unknown_allergen_still_in_missing(self) -> None:
        """Zout (geen allergens, niet allergen_free) MOET in missing staan."""
        result = aggregate_recipe_allergens(self.recipe)
        self.assertIn(self.zout.name, result["missing"])

    def test_known_allergen_in_allergens(self) -> None:
        """Tarwebloem (allergens=["gluten"]) MOET in allergens staan."""
        result = aggregate_recipe_allergens(self.recipe)
        codes = [a["code"] for a in result["allergens"]]
        self.assertIn("gluten", codes)

    def test_allergen_free_in_child_recipe(self) -> None:
        """allergen_free in een child recipe moet ook werken."""
        child = self._recipe("Voordeeg")
        safe_meel = self._ing("Rijstmeel", "bloem", allergen_free=True)
        self._ri(child, safe_meel, Decimal("100"), is_flour=True)
        self._ri(child, self.water, Decimal("100"))

        parent = self._recipe("Samengesteld", final_weight=Decimal("500"))
        self._ri(parent, self.tarwe, Decimal("100"), is_flour=True)
        RecipeComposition.objects.create(
            parent_recipe=parent,
            child_recipe=child,
            role="voorbereiding",
            percentage=Decimal("20"),
        )

        result = aggregate_recipe_allergens(parent)
        self.assertNotIn(self.water.name, result["missing"])
        self.assertNotIn(safe_meel.name, result["missing"])


# =====================================================================
# Item 3: detail API hydration + declaration contract
# =====================================================================


class DetailApiHydrationContractTest(_RecipeTestMixin, MadeFlowTestCase):
    """Detail API moet hydration data retourneren, ongeacht implementatie."""

    def setUp(self) -> None:
        super().setUp()
        self.tarwe = self._ing("Tarwebloem", "bloem")
        self.water = self._ing("Water", "vloeistof")
        self.zout = self._ing("Zout", "zout")

        self.recipe = self._recipe("Hydratie Test", final_weight=Decimal("800"))
        self._ri(self.recipe, self.tarwe, Decimal("100"), is_flour=True, order=0)
        self._ri(self.recipe, self.water, Decimal("65"), order=1)
        self._ri(self.recipe, self.zout, Decimal("2"), order=2)

    def test_hydration_key_exists(self) -> None:
        resp = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/")
        data = json.loads(resp.content)
        self.assertIn("hydration", data)

    def test_total_hydration_correct(self) -> None:
        resp = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/")
        data = json.loads(resp.content)
        self.assertAlmostEqual(data["hydration"]["total_hydration"], 65.0, places=0)

    def test_component_hydration_list(self) -> None:
        resp = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/")
        data = json.loads(resp.content)
        comps = data["hydration"]["component_hydration"]
        self.assertGreaterEqual(len(comps), 1)
        self.assertIn("hydration", comps[0])

    def test_ingredient_declaration_exists(self) -> None:
        resp = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/")
        data = json.loads(resp.content)
        self.assertIn("ingredient_declaration", data)
        self.assertIsNotNone(data["ingredient_declaration"])

    def test_ingredient_declaration_has_allergen_uppercase(self) -> None:
        """Allergeen-ingredienten moeten in UPPERCASE staan."""
        self.tarwe.allergens = ["gluten"]
        self.tarwe.save()

        resp = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/")
        data = json.loads(resp.content)
        decl = data["ingredient_declaration"]
        self.assertIn(self.tarwe.name.upper(), decl)


class DetailApiComposedHydrationTest(_RecipeTestMixin, MadeFlowTestCase):
    """Hydration voor samengesteld recept: per component + totaal."""

    def setUp(self) -> None:
        super().setUp()
        self.tarwe = self._ing("Tarwebloem", "bloem")
        self.rogge = self._ing("Roggemeel", "bloem")
        self.water = self._ing("Water", "vloeistof")
        self.desem = self._ing("Desemstarter", "gist_desem")

        self.voordeeg = self._recipe("Voordeeg", prep_time_hours=12)
        self._ri(self.voordeeg, self.rogge, Decimal("100"), is_flour=True, order=0)
        self._ri(self.voordeeg, self.water, Decimal("100"), order=1)

        self.recipe = self._recipe("Roggebrood", final_weight=Decimal("900"))
        self._ri(self.recipe, self.tarwe, Decimal("100"), is_flour=True, order=0)
        self._ri(self.recipe, self.water, Decimal("65"), order=1)

        RecipeComposition.objects.create(
            parent_recipe=self.recipe,
            child_recipe=self.voordeeg,
            role="voorbereiding",
            percentage=Decimal("20"),
        )

    def test_hydration_has_multiple_components(self) -> None:
        resp = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/")
        data = json.loads(resp.content)
        comps = data["hydration"]["component_hydration"]
        self.assertGreaterEqual(len(comps), 2)

    def test_total_hydration_present(self) -> None:
        resp = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/")
        data = json.loads(resp.content)
        self.assertIsNotNone(data["hydration"]["total_hydration"])
        self.assertGreater(data["hydration"]["total_hydration"], 0)


class DetailApiNoFinalWeightTest(_RecipeTestMixin, MadeFlowTestCase):
    """Recept zonder final_weight: hydration en declaration moeten niet crashen."""

    def setUp(self) -> None:
        super().setUp()
        self.tarwe = self._ing("Tarwebloem", "bloem")
        self.water = self._ing("Water", "vloeistof")

        self.recipe = self._recipe("Geen Gewicht")  # geen final_weight
        self._ri(self.recipe, self.tarwe, Decimal("100"), is_flour=True)
        self._ri(self.recipe, self.water, Decimal("70"))

    def test_detail_api_does_not_crash(self) -> None:
        resp = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/")
        self.assertEqual(resp.status_code, 200)

    def test_hydration_still_available(self) -> None:
        """Hydration moet ook werken zonder final_weight (puur uit percentages)."""
        resp = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/")
        data = json.loads(resp.content)
        self.assertIn("hydration", data)


# =====================================================================
# Item 4: bereidingskaart API contract tests
# =====================================================================


class BereidingskaartSimpleRecipeTest(_RecipeTestMixin, MadeFlowTestCase):
    """Simpel recept: 1 component, geen voorbereiding/afwerking."""

    def setUp(self) -> None:
        super().setUp()
        self.tarwe = self._ing("Tarwebloem", "bloem")
        self.water = self._ing("Water", "vloeistof")
        self.zout = self._ing("Zout", "zout")

        self.recipe = self._recipe("Simpel Brood", final_weight=Decimal("800"))
        self._ri(self.recipe, self.tarwe, Decimal("100"), is_flour=True, order=0)
        self._ri(self.recipe, self.water, Decimal("65"), order=1)
        self._ri(self.recipe, self.zout, Decimal("2"), order=2)

    def test_calc_single_component(self) -> None:
        resp = self.client.get(f"/recipes/api/calculate/{self.recipe.id}/?quantity=1")
        data = json.loads(resp.content)
        self.assertEqual(len(data["components"]), 1)
        self.assertIsNone(data["components"][0]["role"])

    def test_calc_ingredients_have_grams(self) -> None:
        resp = self.client.get(f"/recipes/api/calculate/{self.recipe.id}/?quantity=1")
        data = json.loads(resp.content)
        for ing in data["components"][0]["ingredients"]:
            self.assertGreater(ing["grams"], 0)

    def test_calc_has_totals(self) -> None:
        resp = self.client.get(f"/recipes/api/calculate/{self.recipe.id}/?quantity=1")
        data = json.loads(resp.content)
        self.assertIn(self.tarwe.name, data["totals_per_ingredient"])


class BereidingskaartComposedTest(_RecipeTestMixin, MadeFlowTestCase):
    """Samengesteld recept: voorbereiding + hoofddeeg + afwerking."""

    def setUp(self) -> None:
        super().setUp()
        self.tarwe = self._ing("Tarwebloem", "bloem")
        self.water = self._ing("Water", "vloeistof")
        self.zout = self._ing("Zout", "zout")
        self.sesam = self._ing("Sesamzaad", "overig")
        self.desem = self._ing("Desemstarter", "gist_desem")

        self.voordeeg = self._recipe("Levain", prep_time_hours=8)
        self._ri(self.voordeeg, self.tarwe, Decimal("100"), is_flour=True, order=0)
        self._ri(self.voordeeg, self.water, Decimal("100"), order=1)
        self._ri(self.voordeeg, self.desem, Decimal("10"), order=2)
        PreparationStep.objects.create(
            recipe=self.voordeeg,
            instruction="Meng en laat rijzen",
            duration_minutes=5,
            display_order=0,
        )

        self.topping = self._recipe("Zadentopping")
        self._ri(self.topping, self.sesam, Decimal("100"), order=0)

        self.recipe = self._recipe("Zadenbrood", final_weight=Decimal("750"))
        self._ri(self.recipe, self.tarwe, Decimal("100"), is_flour=True, order=0)
        self._ri(self.recipe, self.water, Decimal("65"), order=1)
        self._ri(self.recipe, self.zout, Decimal("2"), order=2)
        PreparationStep.objects.create(
            recipe=self.recipe,
            instruction="Kneed het deeg",
            duration_minutes=10,
            display_order=0,
        )

        RecipeComposition.objects.create(
            parent_recipe=self.recipe,
            child_recipe=self.voordeeg,
            role="voorbereiding",
            percentage=Decimal("20"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.recipe,
            child_recipe=self.topping,
            role="afwerking",
            percentage=Decimal("5"),
            display_order=1,
        )

    def test_calc_has_three_roles(self) -> None:
        resp = self.client.get(f"/recipes/api/calculate/{self.recipe.id}/?quantity=1")
        data = json.loads(resp.content)
        roles = {c["role"] for c in data["components"]}
        self.assertEqual(roles, {None, "voorbereiding", "afwerking"})

    def test_detail_has_component_prep_steps(self) -> None:
        resp = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/")
        data = json.loads(resp.content)
        voorb = next(c for c in data["components"] if c["role"] == "voorbereiding")
        self.assertEqual(len(voorb["preparation_steps"]), 1)

    def test_detail_has_parent_prep_steps(self) -> None:
        resp = self.client.get(f"/recipes/api/recipes/{self.recipe.id}/")
        data = json.loads(resp.content)
        self.assertEqual(len(data["preparation_steps"]), 1)

    def test_ids_match_between_detail_and_calc(self) -> None:
        detail = json.loads(self.client.get(f"/recipes/api/recipes/{self.recipe.id}/").content)
        calc = json.loads(
            self.client.get(f"/recipes/api/calculate/{self.recipe.id}/?quantity=1").content
        )
        detail_child_ids = {c["child_recipe_id"] for c in detail["components"]}
        calc_child_ids = {c["recipe_id"] for c in calc["components"] if c["role"]}
        self.assertTrue(calc_child_ids.issubset(detail_child_ids))

    def test_calc_component_shape(self) -> None:
        resp = self.client.get(f"/recipes/api/calculate/{self.recipe.id}/?quantity=1")
        data = json.loads(resp.content)
        for comp in data["components"]:
            for key in ("recipe_name", "recipe_id", "role", "ingredients", "hydration"):
                self.assertIn(key, comp, f"Missing key {key}")

    def test_calc_summary_fields(self) -> None:
        resp = self.client.get(f"/recipes/api/calculate/{self.recipe.id}/?quantity=1")
        data = json.loads(resp.content)
        for key in (
            "total_dough_weight",
            "total_flour_weight",
            "piece_weight",
            "production_loss",
            "bake_loss",
            "expected_yield",
            "totals_per_ingredient",
        ):
            self.assertIn(key, data, f"Missing summary key {key}")
