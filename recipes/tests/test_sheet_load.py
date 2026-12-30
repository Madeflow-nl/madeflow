"""Test recipe detail API response structure for sheet loadRecipe.

Loads golden recipes and verifies that the detail API returns the correct
structure for the sheet's loadRecipe to consume: components with
is_main_dough_ingredient, nested_compositions, preparation_steps.

These tests bridge the gap between the golden calc tests (server-side
calculation correctness) and the browser sheet (client-side display).
"""

from __future__ import annotations

import json
from typing import Any

from django.test import RequestFactory

from core.test_base import MadeFlowTestCase
from recipes.management.commands.load_golden_recipes import (
    load_golden_recipes,
)
from recipes.models import Recipe
from recipes.views.recipe_read import recipe_detail_api


class SheetLoadTests(MadeFlowTestCase):
    """Test detail API response structure against golden recipes."""

    def setUp(self) -> None:
        super().setUp()
        load_golden_recipes(self.tenant)
        self.factory = RequestFactory()

    def _get_detail(self, recipe_name: str) -> dict[str, Any]:
        """Fetch recipe detail API response for a golden recipe."""
        recipe = Recipe.objects.get(tenant=self.tenant, name=recipe_name)
        request = self.factory.get(f"/recipes/api/recipes/{recipe.pk}/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = self.user
        response = recipe_detail_api(request, recipe.pk)
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)  # type: ignore[no-any-return]

    # ------------------------------------------------------------------
    # Liberte: voorbereiding met nested ref (Voordeeg -> Speltdesem)
    # ------------------------------------------------------------------

    def test_liberte_has_voordeeg_component(self) -> None:
        """Voordeeg ref in hoofddeeg should appear as component."""
        detail = self._get_detail("Liberte")
        comp_names = [c["child_recipe_name"] for c in detail["components"]]
        self.assertTrue(
            any("Voordeeg" in n for n in comp_names),
            f"Voordeeg not in components: {comp_names}",
        )

    def test_liberte_voordeeg_is_main_dough(self) -> None:
        """Voordeeg (ref in hoofddeeg) must have is_main_dough_ingredient=True.

        Without this flag, the sheet routes the component to the
        afwerking branch instead of adding a childRef row in hoofddeeg.
        """
        detail = self._get_detail("Liberte")
        voordeeg = next(
            (c for c in detail["components"] if "Voordeeg" in c["child_recipe_name"]),
            None,
        )
        assert voordeeg is not None, "Voordeeg component not found"
        self.assertTrue(
            voordeeg["is_main_dough_ingredient"],
            "Voordeeg should be is_main_dough_ingredient",
        )

    def test_liberte_voordeeg_has_ingredients(self) -> None:
        """Voordeeg component should carry its own ingredients."""
        detail = self._get_detail("Liberte")
        voordeeg = next(c for c in detail["components"] if "Voordeeg" in c["child_recipe_name"])
        self.assertGreater(len(voordeeg["ingredients"]), 0)

    def test_liberte_nested_speltdesem(self) -> None:
        """Speltdesem (ref inside Voordeeg) should appear in nested_compositions."""
        detail = self._get_detail("Liberte")
        nested_names = [n["recipe_name"] for n in detail.get("nested_compositions", [])]
        self.assertTrue(
            any("Speltdesem" in n for n in nested_names),
            f"Speltdesem not in nested_compositions: {nested_names}",
        )

    def test_liberte_nested_parent_chain(self) -> None:
        """Speltdesem's parent_recipe_id should point to Voordeeg."""
        detail = self._get_detail("Liberte")
        voordeeg = next(c for c in detail["components"] if "Voordeeg" in c["child_recipe_name"])
        speltdesem = next(
            n for n in detail["nested_compositions"] if "Speltdesem" in n["recipe_name"]
        )
        self.assertEqual(speltdesem["parent_recipe_id"], voordeeg["child_recipe_id"])

    def test_liberte_grams_sum(self) -> None:
        """Main ingredients + Voordeeg ingredient grams should total ~7800g."""
        detail = self._get_detail("Liberte")
        main_grams = sum(float(i["amount_grams"] or 0) for i in detail["ingredients"])
        voordeeg = next(c for c in detail["components"] if "Voordeeg" in c["child_recipe_name"])
        vd_grams = sum(float(i["amount_grams"] or 0) for i in voordeeg["ingredients"])
        self.assertAlmostEqual(main_grams + vd_grams, 7800, delta=100)

    # ------------------------------------------------------------------
    # Cereal: wrapper van Zondag met Soaker voorbereiding
    # ------------------------------------------------------------------

    def test_cereal_has_basisdeeg(self) -> None:
        """Cereal wraps Zondag as basisdeeg."""
        detail = self._get_detail("Cereal")
        basis = [c for c in detail["components"] if c["role"] == "basisdeeg"]
        self.assertEqual(len(basis), 1)
        self.assertIn("Zondag", basis[0]["child_recipe_name"])

    def test_cereal_soaker_is_main_dough(self) -> None:
        """Soaker (ref in hoofddeeg) must be is_main_dough_ingredient."""
        detail = self._get_detail("Cereal")
        soaker = next(
            (c for c in detail["components"] if "Soaker" in c["child_recipe_name"]),
            None,
        )
        assert soaker is not None, "Soaker not found"
        self.assertTrue(soaker["is_main_dough_ingredient"])

    def test_cereal_nested_from_zondag(self) -> None:
        """Cereal should inherit nested compositions from Zondag."""
        detail = self._get_detail("Cereal")
        nested_names = [n["recipe_name"] for n in detail.get("nested_compositions", [])]
        self.assertTrue(len(nested_names) >= 2, f"Expected >= 2 nested, got: {nested_names}")

    # ------------------------------------------------------------------
    # Wit desembrood: simpel recept met 1 voorbereiding
    # ------------------------------------------------------------------

    def test_levain_blond_is_main_dough(self) -> None:
        """Levain (ref in hoofddeeg) must be is_main_dough_ingredient."""
        detail = self._get_detail("Wit desembrood")
        comps = detail["components"]
        self.assertEqual(len(comps), 1)
        self.assertTrue(comps[0]["is_main_dough_ingredient"])

    def test_levain_blond_has_ingredients(self) -> None:
        """Levain component should have its own ingredients."""
        detail = self._get_detail("Wit desembrood")
        self.assertGreater(len(detail["components"][0]["ingredients"]), 0)
