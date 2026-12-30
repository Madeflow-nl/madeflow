"""Tests for recipes.services.calc.integrations — full result orchestration."""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from recipes.services.calc.integrations import compute_full_result
from recipes.services.calc.types import IngredientPayload
from recipes.tests.calc_helpers import (
    make_component as _comp,
)
from recipes.tests.calc_helpers import (
    make_ingredient as _ing,
)
from recipes.tests.calc_helpers import (
    make_payload as _payload,
)

_D0 = Decimal("0")


class FullResultTests(SimpleTestCase):
    """compute_full_result produces a complete CalculationResult."""

    def test_simple_recipe(self) -> None:
        p = _payload(
            quantity=10,
            piece_weight="500",
            ingredients=(
                _ing(
                    "Tarwebloem",
                    ingredient_id=1,
                    pct="100",
                    is_flour=True,
                    category="bloem",
                    allergens=("gluten (tarwe)",),
                ),
                _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
            ),
        )
        result = compute_full_result(p)

        self.assertEqual(result.recipe_name, "Test")
        self.assertEqual(result.quantity, 10)
        self.assertAlmostEqual(float(result.total_dough_weight), 5000, delta=1)
        assert result.hydration is not None
        self.assertAlmostEqual(float(result.hydration), 65.0, delta=0.1)

    def test_allergens_collected(self) -> None:
        p = _payload(
            ingredients=(
                _ing(
                    "Bloem",
                    ingredient_id=1,
                    pct="100",
                    is_flour=True,
                    category="bloem",
                    allergens=("gluten (tarwe)",),
                ),
                _ing("Melk", ingredient_id=2, pct="30", category="vloeistof", allergens=("melk",)),
                _ing("Zout", ingredient_id=3, pct="2"),
            ),
        )
        result = compute_full_result(p)
        codes = [a.code for a in result.allergens.allergens]
        self.assertIn("gluten (tarwe)", codes)
        self.assertIn("melk", codes)
        self.assertEqual(len(result.allergens.missing), 0)

    def test_allergens_missing_tracked(self) -> None:
        """Ingredient without allergens and not allergen_free is flagged."""
        p = _payload(
            ingredients=(
                IngredientPayload(
                    ingredient_id=1,
                    name="Bloem",
                    percentage=Decimal("100"),
                    amount_grams=None,
                    is_flour=True,
                    category="bloem",
                    allergens=(),
                    allergen_free=False,  # not verified → should appear in missing
                ),
            ),
        )
        result = compute_full_result(p)
        self.assertIn("Bloem", result.allergens.missing)

    def test_allergens_from_child_components(self) -> None:
        """Allergens from nested components are included."""
        p = _payload(
            recipe_id=1,
            ingredients=(),
            components=(
                _comp(
                    "Basis",
                    "basisdeeg",
                    recipe_id=10,
                    ingredients=(
                        _ing(
                            "Bloem",
                            ingredient_id=1,
                            pct="100",
                            is_flour=True,
                            category="bloem",
                            allergens=("gluten (tarwe)",),
                        ),
                        _ing(
                            "Melk",
                            ingredient_id=2,
                            pct="50",
                            category="vloeistof",
                            allergens=("melk",),
                        ),
                    ),
                ),
            ),
        )
        result = compute_full_result(p)
        codes = sorted(a.code for a in result.allergens.allergens)
        self.assertEqual(codes, ["gluten (tarwe)", "melk"])


class NutritionTests(SimpleTestCase):
    """Nutrition computation from ingredient data."""

    def _make_flour_payload(self, energy_kj: str = "1460") -> None:
        """Build a payload with one flour ingredient with known nutrition."""
        self.payload = _payload(
            quantity=1,
            piece_weight="1000",
            ingredients=(
                _ing(
                    "Bloem",
                    ingredient_id=1,
                    pct="100",
                    is_flour=True,
                    category="bloem",
                ),
            ),
        )

    def test_nutrition_per_100g(self) -> None:
        """Single ingredient: nutrition per 100g equals the ingredient's values."""
        p = _payload(
            quantity=1,
            piece_weight="1000",
            ingredients=(
                IngredientPayload(
                    ingredient_id=1,
                    name="Bloem",
                    percentage=Decimal("100"),
                    amount_grams=None,
                    is_flour=True,
                    category="bloem",
                    allergens=(),
                    allergen_free=True,
                    energy_kj=Decimal("1460"),
                    fat=Decimal("1.1"),
                    saturated_fat=Decimal("0.20"),
                    carbohydrates=Decimal("72.0"),
                    sugars=Decimal("1.0"),
                    protein=Decimal("10.0"),
                    salt=Decimal("0.01"),
                ),
            ),
        )
        result = compute_full_result(p)
        nv = result.nutrition_per_100g
        self.assertTrue(nv.is_complete)
        # Single ingredient at 100% → nutrition per 100g = ingredient values
        self.assertEqual(nv.energy_kj, Decimal("1460"))
        self.assertEqual(nv.fat, Decimal("1.1"))
        self.assertEqual(nv.protein, Decimal("10.0"))

    def test_nutrition_weighted_average(self) -> None:
        """Two ingredients: nutrition is weight-averaged."""
        p = _payload(
            quantity=1,
            piece_weight="1000",
            ingredients=(
                IngredientPayload(
                    ingredient_id=1,
                    name="Bloem",
                    percentage=Decimal("100"),
                    amount_grams=None,
                    is_flour=True,
                    category="bloem",
                    allergens=(),
                    allergen_free=True,
                    energy_kj=Decimal("1400"),
                    fat=Decimal("2.0"),
                    saturated_fat=Decimal("0.50"),
                    carbohydrates=Decimal("70.0"),
                    sugars=Decimal("2.0"),
                    protein=Decimal("10.0"),
                    salt=Decimal("0.00"),
                ),
                IngredientPayload(
                    ingredient_id=2,
                    name="Water",
                    percentage=Decimal("65"),
                    amount_grams=None,
                    is_flour=False,
                    category="vloeistof",
                    allergens=(),
                    allergen_free=True,
                    energy_kj=Decimal("0"),
                    fat=Decimal("0"),
                    saturated_fat=Decimal("0"),
                    carbohydrates=Decimal("0"),
                    sugars=Decimal("0"),
                    protein=Decimal("0"),
                    salt=Decimal("0"),
                ),
            ),
        )
        result = compute_full_result(p)
        nv = result.nutrition_per_100g
        # total_pct=165, flour_weight=1000/1.65≈606.06, water≈393.94
        # Flour is 60.6% of total → energy per 100g ≈ 1400 * 0.606 ≈ 848.5
        self.assertAlmostEqual(float(nv.energy_kj), 848, delta=5)
        # Fat ≈ 2.0 * 0.606 ≈ 1.2
        self.assertAlmostEqual(float(nv.fat), 1.2, delta=0.1)

    def test_nutrition_missing_data(self) -> None:
        """Ingredient without nutrition → is_complete=False, name in missing."""
        p = _payload(
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
            ),
        )
        result = compute_full_result(p)
        nv = result.nutrition_per_100g
        self.assertFalse(nv.is_complete)
        self.assertIn("Bloem", nv.missing_ingredients)

    def test_nutrition_per_piece(self) -> None:
        """Per-piece nutrition scales with piece_weight."""
        p = _payload(
            quantity=10,
            piece_weight="100",
            ingredients=(
                IngredientPayload(
                    ingredient_id=1,
                    name="Bloem",
                    percentage=Decimal("100"),
                    amount_grams=None,
                    is_flour=True,
                    category="bloem",
                    allergens=(),
                    allergen_free=True,
                    energy_kj=Decimal("1000"),
                    fat=Decimal("5.0"),
                    saturated_fat=Decimal("1.00"),
                    carbohydrates=Decimal("50.0"),
                    sugars=Decimal("3.0"),
                    protein=Decimal("8.0"),
                    salt=Decimal("0.50"),
                ),
            ),
        )
        result = compute_full_result(p)
        # Per 100g = ingredient values (single ingredient at 100%)
        self.assertEqual(result.nutrition_per_100g.energy_kj, Decimal("1000"))
        # Per piece (100g) = same as per 100g
        assert result.nutrition_per_piece is not None
        self.assertEqual(result.nutrition_per_piece.energy_kj, Decimal("1000"))


class DeclarationTests(SimpleTestCase):
    """Ingredient declaration generation."""

    def test_sorted_by_weight(self) -> None:
        p = _payload(
            ingredients=(
                _ing(
                    "Bloem",
                    ingredient_id=1,
                    pct="100",
                    is_flour=True,
                    category="bloem",
                    allergens=("gluten (tarwe)",),
                ),
                _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
                _ing("Zout", ingredient_id=3, pct="2"),
            ),
        )
        result = compute_full_result(p)
        parts = result.ingredient_declaration.parts
        # Bloem > Water > Zout by weight
        self.assertEqual(parts[0], "BLOEM")  # allergen → uppercase
        self.assertEqual(parts[1], "water")
        self.assertEqual(parts[2], "zout")

    def test_allergen_formatting(self) -> None:
        p = _payload(
            ingredients=(
                _ing(
                    "Bloem",
                    ingredient_id=1,
                    pct="100",
                    is_flour=True,
                    category="bloem",
                    allergens=("gluten",),
                ),
                _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
            ),
        )
        result = compute_full_result(p)
        html = result.ingredient_declaration.html
        self.assertIn("<strong>BLOEM</strong>", html)
        self.assertIn("water", html)
        self.assertNotIn("<strong>water", html)

    def test_cross_component_totals(self) -> None:
        """Same ingredient in parent and child: grams summed for declaration."""
        p = _payload(
            recipe_id=1,
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="70", is_flour=True, category="bloem"),
            ),
            components=(
                _comp(
                    "Voordeeg",
                    "voorbereiding",
                    recipe_id=10,
                    pct="30",
                    ingredients=(
                        _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                        _ing("Water", ingredient_id=2, pct="100", category="vloeistof"),
                    ),
                ),
            ),
        )
        result = compute_full_result(p)
        # Bloem appears in both parent and voordeeg — should be combined
        parts_lower = [p.lower() for p in result.ingredient_declaration.parts]
        self.assertEqual(parts_lower[0], "bloem")  # most by weight


class CostTests(SimpleTestCase):
    """Cost computation from ingredient cost_per_kg."""

    def test_cost_computed(self) -> None:
        p = _payload(
            quantity=10,
            piece_weight="100",
            ingredients=(
                IngredientPayload(
                    ingredient_id=1,
                    name="Bloem",
                    percentage=Decimal("100"),
                    amount_grams=None,
                    is_flour=True,
                    category="bloem",
                    allergens=(),
                    allergen_free=True,
                    cost_per_kg=Decimal("0.80"),
                ),
            ),
        )
        result = compute_full_result(p)
        assert result.cost is not None
        # 1000g total at 0.80/kg = 0.80
        self.assertAlmostEqual(float(result.cost.total_cost), 0.80, delta=0.01)
        # Per piece: 0.80 / 10 = 0.08
        assert result.cost.cost_per_piece is not None
        self.assertAlmostEqual(float(result.cost.cost_per_piece), 0.08, delta=0.01)

    def test_no_cost_data(self) -> None:
        p = _payload(
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
            ),
        )
        result = compute_full_result(p)
        self.assertIsNone(result.cost)


class MetricsTests(SimpleTestCase):
    """Derived metrics: hydration, ppf, yield."""

    def test_loss_factors(self) -> None:
        p = _payload(
            quantity=1,
            piece_weight="1000",
            production_loss="10",
            bake_loss="5",
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
            ),
        )
        result = compute_full_result(p)
        # target = 1000 / (0.90 * 0.95) = 1169.59
        self.assertAlmostEqual(float(result.total_dough_weight), 1169.59, delta=1)
        # expected yield = 1169.59 x (0.90 x 0.95) = 1000 (R7b)
        self.assertAlmostEqual(float(result.expected_yield), 1000, delta=0.01)

    def test_percent_prefermented_flour(self) -> None:
        p = _payload(
            recipe_id=1,
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
            ),
            components=(
                _comp(
                    "Levain",
                    "voorbereiding",
                    recipe_id=10,
                    pct="30",
                    ingredients=(
                        _ing("Rogge", ingredient_id=3, pct="100", is_flour=True, category="bloem"),
                        _ing("Water", ingredient_id=4, pct="100", category="vloeistof"),
                    ),
                ),
            ),
        )
        result = compute_full_result(p)
        assert result.percent_prefermented_flour is not None
        self.assertGreater(result.percent_prefermented_flour, _D0)
