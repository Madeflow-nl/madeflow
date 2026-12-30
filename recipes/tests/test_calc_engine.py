"""Tests for recipes.services.calc.engine — pure gram calculation.

All tests use hand-built payloads, no database.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from recipes.services.calc.engine import calculate_components
from recipes.services.calc.errors import CalculationError
from recipes.tests.calc_helpers import (
    grams_by_name,
)
from recipes.tests.calc_helpers import (
    make_component as _comp,
)
from recipes.tests.calc_helpers import (
    make_ingredient as _ing,
)
from recipes.tests.calc_helpers import (
    make_payload as _payload,
)

# ---------------------------------------------------------------------------
# Pct mode
# ---------------------------------------------------------------------------


class PctModeTests(SimpleTestCase):
    """Baker's percentage mode: ingredients have percentage values."""

    def test_simple_recipe(self) -> None:
        """Flour 100%, water 65%, salt 2% → target 1000g."""
        p = _payload(
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
                _ing("Zout", ingredient_id=3, pct="2"),
            ),
        )
        results = calculate_components(p)
        self.assertEqual(len(results), 1)
        self.assertEqual(len(results[0].ingredients), 3)

        # total_pct = 167, flour_weight = 1000 / 1.67 ≈ 598.80
        total = sum(r.grams for r in results[0].ingredients)
        self.assertAlmostEqual(float(total), 1000, delta=1)

        by = grams_by_name(results)
        self.assertGreater(by["Bloem"], by["Water"])
        self.assertGreater(by["Water"], by["Zout"])

    def test_hydration(self) -> None:
        p = _payload(
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
            ),
        )
        results = calculate_components(p)
        self.assertEqual(results[0].hydration, Decimal("65.0"))

    def test_quantity_scales_target(self) -> None:
        p = _payload(
            quantity=10,
            piece_weight="100",
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
            ),
        )
        results = calculate_components(p)
        total = sum(r.grams for r in results[0].ingredients)
        self.assertAlmostEqual(float(total), 1000, delta=1)

    def test_with_voorbereiding_pct(self) -> None:
        """Voorbereiding with percentage: gets pct x flour_weight as target."""
        p = _payload(
            recipe_id=1,
            piece_weight="1000",
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
                _ing("Zout", ingredient_id=3, pct="2"),
            ),
            components=(
                _comp(
                    "Levain",
                    "voorbereiding",
                    recipe_id=10,
                    pct="30",
                    prep_time_hours=16,
                    ingredients=(
                        _ing(
                            "Roggemeel", ingredient_id=4, pct="100", is_flour=True, category="bloem"
                        ),
                        _ing("Water", ingredient_id=5, pct="100", category="vloeistof"),
                    ),
                ),
            ),
        )
        results = calculate_components(p)
        self.assertEqual(len(results), 2)

        levain = results[1]
        self.assertEqual(levain.recipe_name, "Levain")
        self.assertEqual(levain.role, "voorbereiding")
        self.assertEqual(levain.prep_time_hours, 16)
        levain_total = sum(r.grams for r in levain.ingredients)
        self.assertAlmostEqual(float(levain_total), 152.3, delta=1)

    def test_loss_factors(self) -> None:
        """Production loss and bake loss increase the target."""
        p = _payload(
            piece_weight="1000",
            production_loss="10",
            bake_loss="5",
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                _ing("Water", ingredient_id=2, pct="50", category="vloeistof"),
            ),
        )
        results = calculate_components(p)
        total = sum(r.grams for r in results[0].ingredients)
        # 1000 / (0,90 x 0,95) = 1169,59
        self.assertAlmostEqual(float(total), 1169.59, delta=1)


# ---------------------------------------------------------------------------
# Gram mode (no basisdeeg)
# ---------------------------------------------------------------------------


class GramModeTests(SimpleTestCase):
    """Gram mode without basisdeeg: proportional distribution."""

    def test_proportional_scaling(self) -> None:
        """Ingredients 300+200=500g, target 1000g → scale 2x."""
        p = _payload(
            piece_weight="1000",
            ingredients=(
                _ing("Suiker", ingredient_id=1, grams="300"),
                _ing("Boter", ingredient_id=2, grams="200"),
            ),
        )
        results = calculate_components(p)
        by = grams_by_name(results)
        self.assertEqual(by["Suiker"], Decimal("600.00"))
        self.assertEqual(by["Boter"], Decimal("400.00"))

    def test_scale_one(self) -> None:
        """Ingredients already sum to target → no scaling."""
        p = _payload(
            piece_weight="500",
            ingredients=(
                _ing("A", ingredient_id=1, grams="300"),
                _ing("B", ingredient_id=2, grams="200"),
            ),
        )
        results = calculate_components(p)
        by = grams_by_name(results)
        self.assertEqual(by["A"], Decimal("300.00"))
        self.assertEqual(by["B"], Decimal("200.00"))

    def test_with_composition(self) -> None:
        """Gram composition included in proportional distribution."""
        p = _payload(
            recipe_id=1,
            piece_weight="1000",
            ingredients=(_ing("Boter", ingredient_id=1, grams="600"),),
            components=(
                _comp(
                    "Vulling",
                    "voorbereiding",
                    recipe_id=10,
                    grams="400",
                    ingredients=(
                        _ing("Amandel", ingredient_id=2, grams="250"),
                        _ing("Suiker", ingredient_id=3, grams="150"),
                    ),
                ),
            ),
        )
        results = calculate_components(p)
        by = grams_by_name(results, 0)
        self.assertEqual(by["Boter"], Decimal("600.00"))
        vulling = results[1]
        vulling_total = sum(r.grams for r in vulling.ingredients)
        self.assertAlmostEqual(float(vulling_total), 400, delta=1)


# ---------------------------------------------------------------------------
# Basisdeeg (rest weight)
# ---------------------------------------------------------------------------


class BasisdeegTests(SimpleTestCase):
    """Wrapper recipes with basisdeeg component."""

    def test_pure_wrapper(self) -> None:
        """No own ingredients → basisdeeg gets full target."""
        p = _payload(
            recipe_id=1,
            piece_weight="1000",
            ingredients=(),
            components=(
                _comp(
                    "Brooddeeg",
                    "basisdeeg",
                    recipe_id=10,
                    ingredients=(
                        _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                        _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
                        _ing("Zout", ingredient_id=3, pct="2"),
                    ),
                ),
            ),
        )
        results = calculate_components(p)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].recipe_name, "Test")
        self.assertEqual(len(results[0].ingredients), 0)

        basis = results[1]
        self.assertEqual(basis.recipe_name, "Brooddeeg")
        self.assertEqual(basis.role, "basisdeeg")
        self.assertEqual(basis.depth, 1)
        self.assertEqual(basis.parent_recipe_id, 1)
        basis_total = sum(r.grams for r in basis.ingredients)
        self.assertAlmostEqual(float(basis_total), 1000, delta=1)

    def test_wrapper_with_voorbereiding(self) -> None:
        """Voorbereiding 200g → basisdeeg gets 800g of 1000g target."""
        p = _payload(
            recipe_id=1,
            piece_weight="1000",
            ingredients=(),
            components=(
                _comp(
                    "Soaker",
                    "voorbereiding",
                    recipe_id=20,
                    grams="200",
                    ingredients=(
                        _ing("Zaden", ingredient_id=10, grams="100"),
                        _ing("Water", ingredient_id=11, grams="100", category="vloeistof"),
                    ),
                ),
                _comp(
                    "Brooddeeg",
                    "basisdeeg",
                    recipe_id=30,
                    ingredients=(
                        _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                        _ing("Water", ingredient_id=2, pct="60", category="vloeistof"),
                    ),
                ),
            ),
        )
        results = calculate_components(p)
        self.assertEqual(len(results), 3)
        self.assertAlmostEqual(
            float(sum(r.grams for r in results[1].ingredients)),
            200,
            delta=1,
        )
        self.assertAlmostEqual(
            float(sum(r.grams for r in results[2].ingredients)),
            800,
            delta=1,
        )

    def test_wrapper_with_own_ingredients(self) -> None:
        """Own ingredients 100g → basisdeeg gets 900g of 1000g target."""
        p = _payload(
            recipe_id=1,
            piece_weight="1000",
            ingredients=(_ing("Rozijnen", ingredient_id=5, grams="100"),),
            components=(
                _comp(
                    "Brooddeeg",
                    "basisdeeg",
                    recipe_id=30,
                    ingredients=(
                        _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                        _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
                    ),
                ),
            ),
        )
        results = calculate_components(p)
        basis_total = sum(r.grams for r in results[1].ingredients)
        self.assertAlmostEqual(float(basis_total), 900, delta=1)

    def test_basisdeeg_recursive(self) -> None:
        """Basisdeeg with its own voorbereiding (2-level deep)."""
        levain = _comp(
            "Levain",
            "voorbereiding",
            recipe_id=50,
            pct="30",
            ingredients=(
                _ing("Roggemeel", ingredient_id=4, pct="100", is_flour=True, category="bloem"),
                _ing("Water", ingredient_id=5, pct="100", category="vloeistof"),
            ),
        )
        p = _payload(
            recipe_id=1,
            piece_weight="1000",
            ingredients=(),
            components=(
                _comp(
                    "Brooddeeg",
                    "basisdeeg",
                    recipe_id=10,
                    ingredients=(
                        _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                        _ing("Water", ingredient_id=2, pct="65", category="vloeistof"),
                        _ing("Zout", ingredient_id=3, pct="2"),
                    ),
                    children=(levain,),
                ),
            ),
        )
        results = calculate_components(p)
        self.assertEqual(len(results), 3)
        self.assertEqual(results[2].recipe_name, "Levain")
        self.assertEqual(results[2].depth, 2)


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


class EdgeCaseTests(SimpleTestCase):
    def test_circular_reference(self) -> None:
        p = _payload(
            recipe_id=1,
            ingredients=(),
            components=(
                _comp(
                    "Self",
                    "voorbereiding",
                    recipe_id=1,
                    grams="500",
                    ingredients=(_ing("A", ingredient_id=1, grams="500"),),
                ),
            ),
        )
        with self.assertRaises(CalculationError):
            calculate_components(p)

    def test_empty_recipe(self) -> None:
        p = _payload(ingredients=(), components=())
        results = calculate_components(p)
        self.assertEqual(len(results), 1)
        self.assertEqual(len(results[0].ingredients), 0)

    def test_basisdeeg_exceeds_target(self) -> None:
        """Known components exceed target → basisdeeg produces empty component."""
        p = _payload(
            recipe_id=1,
            piece_weight="100",
            ingredients=(_ing("A", ingredient_id=1, grams="150"),),
            components=(
                _comp(
                    "Basis",
                    "basisdeeg",
                    recipe_id=10,
                    ingredients=(
                        _ing("B", ingredient_id=2, pct="100", is_flour=True, category="bloem"),
                    ),
                ),
            ),
        )
        results = calculate_components(p)
        basis = [r for r in results if r.role == "basisdeeg"][0]
        self.assertEqual(len(basis.ingredients), 0)

    def test_component_depth_tracking(self) -> None:
        p = _payload(
            recipe_id=1,
            piece_weight="1000",
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
            ),
            components=(
                _comp(
                    "Child",
                    "voorbereiding",
                    recipe_id=10,
                    pct="30",
                    ingredients=(
                        _ing("A", ingredient_id=2, pct="100", is_flour=True, category="bloem"),
                    ),
                    children=(
                        _comp(
                            "Grandchild",
                            "voorbereiding",
                            recipe_id=20,
                            pct="50",
                            ingredients=(
                                _ing(
                                    "B", ingredient_id=3, pct="100", is_flour=True, category="bloem"
                                ),
                            ),
                        ),
                    ),
                ),
            ),
        )
        results = calculate_components(p)
        self.assertEqual(results[0].depth, 0)
        self.assertEqual(results[1].depth, 1)
        self.assertEqual(results[2].depth, 2)
