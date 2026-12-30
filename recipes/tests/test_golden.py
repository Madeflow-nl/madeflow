"""Golden recipe tests: de rekenkern tegen 19 vastgelegde recepten.

Dertien recepten zijn eigen recepten van de projecteigenaar; hun verwachte waarden zijn
door de bakker gecontroleerd, dus een afwijking wijst op een fout in de rekenkern. De zes
andere (Wit desembrood, Donker desembrood, Grijsbrood, Spelt-eenkoornbrood, Zadenbrood en
Croissant) zijn voorbeeldrecepten; hun verwachte waarden zijn een momentopname van de
rekenkern en vangen alleen ongewilde verandering.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.management.commands.load_golden_recipes import (
    GOLDEN_PATH,
    load_golden_recipes,
)
from recipes.models import Recipe
from recipes.services.recipe_allergens import aggregate_recipe_allergens
from recipes.services.recipe_calc import calculate
from recipes.services.recipe_declarations import generate_ingredient_declaration


def _strip_html(html: str) -> str:
    """Strip HTML tags and normalize whitespace."""
    return re.sub(r"<[^>]+>", "", html).strip()


def _declaration_ingredients(declaration_html: str) -> list[str]:
    """Extract ingredient names from HTML declaration, lowercase."""
    plain = _strip_html(declaration_html)
    return [name.strip().lower() for name in plain.split(",") if name.strip()]


class GoldenRecipeTests(MadeFlowTestCase):
    """Rekenkern tegen 13 door de bakker gecontroleerde recepten en 6 voorbeeldrecepten."""

    def setUp(self) -> None:
        super().setUp()
        load_golden_recipes(self.tenant)
        with open(GOLDEN_PATH) as f:
            data = json.load(f)
        self._golden_by_name: dict[str, dict[str, Any]] = {r["name"]: r for r in data["recipes"]}

    def _assert_golden(self, recipe_name: str) -> None:
        golden = self._golden_by_name[recipe_name]
        expected = golden["expected"]
        settings = golden.get("settings", {})

        recipe = Recipe.objects.get(tenant=self.tenant, name=recipe_name)
        quantity = settings.get("aantal_stuks", 1)
        expected_total = Decimal(str(expected["totaal_deeg_g"]))
        # Use expected total as target, not stuksgewicht — baker ingredient
        # grams don't always match the label target exactly.
        # Loss factors are set to 0: the golden data represents the recipe
        # (actual ingredient sums), not a production plan with overage.
        piece_weight = expected_total / Decimal(str(quantity))

        # --- 1. Calculate ---
        result = calculate(
            recipe=recipe,
            quantity=quantity,
            stuksgewicht=piece_weight,
        )

        # --- 2. Total dough weight ---
        self.assertAlmostEqual(
            float(result.total_dough_weight),
            float(expected_total),
            delta=float(expected_total) * 0.01,
            msg=f"{recipe_name}: total_dough_weight",
        )

        # --- 3. Allergens ---
        allergen_result = aggregate_recipe_allergens(recipe)
        actual_codes = sorted({a["code"] for a in allergen_result["allergens"]})
        expected_codes = sorted(expected.get("allergenen_lijst", []))
        self.assertEqual(
            actual_codes,
            expected_codes,
            msg=f"{recipe_name}: allergenen",
        )

        # --- 4. Nutrition per 100g ---
        if result.nutrition_per_100g and expected.get("nutrition_per_100g"):
            exp_nutr = expected["nutrition_per_100g"]
            nutr = result.nutrition_per_100g

            # kcal comparison (golden uses kcal, calc engine converts kJ→kcal)
            if "kcal" in exp_nutr:
                self.assertAlmostEqual(
                    float(nutr.energy_kcal),
                    exp_nutr["kcal"],
                    delta=exp_nutr["kcal"] * 0.05,
                    msg=f"{recipe_name}: nutrition kcal",
                )

            # Macros (5% tolerance for rounding differences)
            macro_map = {
                "eiwit": "protein",
                "vet": "fat",
                "verz": "saturated_fat",
                "koolh": "carbohydrates",
                "suiker": "sugars",
                "zout": "salt",
            }
            for json_key, attr in macro_map.items():
                if json_key in exp_nutr:
                    actual_val = float(getattr(nutr, attr))
                    expected_val = exp_nutr[json_key]
                    tolerance = max(abs(expected_val) * 0.05, 0.5)
                    self.assertAlmostEqual(
                        actual_val,
                        expected_val,
                        delta=tolerance,
                        msg=f"{recipe_name}: nutrition {json_key}",
                    )

        # --- 5. Ingredient declaration ---
        if expected.get("declaratie"):
            declaration_html = generate_ingredient_declaration(recipe, result)
            actual_ingredients = _declaration_ingredients(declaration_html)
            expected_ingredients = [
                name.strip().lower() for name in expected["declaratie"].split(",") if name.strip()
            ]
            # Compare as sets (same ingredients present)
            self.assertEqual(
                set(actual_ingredients),
                set(expected_ingredients),
                msg=f"{recipe_name}: declaratie ingrediënten (set)",
            )
            # Compare order (heaviest first, EU 1169/2011)
            self.assertEqual(
                actual_ingredients,
                expected_ingredients,
                msg=f"{recipe_name}: declaratie volgorde",
            )

    # --- 19 golden recipe tests ---

    def test_liberte(self) -> None:
        self._assert_golden("Liberte")

    def test_germe(self) -> None:
        self._assert_golden("Germé")

    def test_masteluin(self) -> None:
        self._assert_golden("Masteluin")

    def test_stokbrood(self) -> None:
        self._assert_golden("Stokbrood")

    def test_lebrain(self) -> None:
        self._assert_golden("Lebrain")

    def test_zondag(self) -> None:
        self._assert_golden("Zondag")

    def test_cereal(self) -> None:
        self._assert_golden("Cereal")

    def test_stok_cereal(self) -> None:
        self._assert_golden("Stok Cereal")

    def test_rozijnen(self) -> None:
        self._assert_golden("Rozijnen")

    def test_couronne(self) -> None:
        self._assert_golden("Couronne")

    def test_spijs(self) -> None:
        self._assert_golden("Spijs")

    def test_gevulde_speculaas(self) -> None:
        self._assert_golden("Gevulde Speculaas")

    def test_boterkoek(self) -> None:
        self._assert_golden("Boterkoek")

    def test_levain_blond(self) -> None:
        self._assert_golden("Wit desembrood")

    def test_houthakker(self) -> None:
        self._assert_golden("Donker desembrood")

    def test_pain_gris(self) -> None:
        self._assert_golden("Grijsbrood")

    def test_spelt_eenkoorn(self) -> None:
        self._assert_golden("Spelt-eenkoornbrood")

    def test_granen_zaden(self) -> None:
        self._assert_golden("Zadenbrood")

    def test_croissant(self) -> None:
        self._assert_golden("Croissant")
