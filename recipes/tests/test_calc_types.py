"""Tests for recipes.services.calc types and errors."""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from recipes.services.calc.errors import CalculationError, RecipeValidationError
from recipes.services.calc.types import (
    AllergenEntry,
    AllergenReport,
    CalculationResult,
    ComponentPayload,
    ComponentResult,
    CostReport,
    IngredientDeclaration,
    IngredientPayload,
    IngredientResult,
    NutritionValues,
    RecipePayload,
)


class IngredientPayloadTests(SimpleTestCase):
    def test_construct(self) -> None:
        ip = IngredientPayload(
            ingredient_id=1,
            name="Tarwebloem",
            percentage=Decimal("100"),
            amount_grams=None,
            is_flour=True,
            category="bloem",
            allergens=("gluten",),
            allergen_free=False,
        )
        self.assertEqual(ip.name, "Tarwebloem")
        self.assertEqual(ip.allergens, ("gluten",))

    def test_frozen(self) -> None:
        ip = IngredientPayload(
            ingredient_id=1,
            name="Water",
            percentage=None,
            amount_grams=Decimal("500"),
            is_flour=False,
            category="vloeistof",
            allergens=(),
            allergen_free=True,
        )
        with self.assertRaises(AttributeError):
            ip.name = "Nope"  # type: ignore[misc]

    def test_optional_nutrition_defaults_none(self) -> None:
        ip = IngredientPayload(
            ingredient_id=1,
            name="Zout",
            percentage=Decimal("2"),
            amount_grams=None,
            is_flour=False,
            category="zout",
            allergens=(),
            allergen_free=True,
        )
        self.assertIsNone(ip.energy_kj)
        self.assertIsNone(ip.cost_per_kg)


class ComponentPayloadTests(SimpleTestCase):
    def test_construct_with_children(self) -> None:
        child = ComponentPayload(
            recipe_id=10,
            recipe_name="Desem",
            role="voorbereiding",
            percentage=Decimal("30"),
            amount_grams=None,
            prep_time_hours=16,
            ingredients=(),
            children=(),
        )
        parent = ComponentPayload(
            recipe_id=5,
            recipe_name="Voordeeg",
            role="voorbereiding",
            percentage=Decimal("50"),
            amount_grams=None,
            prep_time_hours=12,
            ingredients=(),
            children=(child,),
        )
        self.assertEqual(len(parent.children), 1)
        self.assertEqual(parent.children[0].recipe_name, "Desem")


class RecipePayloadTests(SimpleTestCase):
    def _make(self, **overrides: object) -> RecipePayload:
        defaults: dict[str, object] = {
            "recipe_id": 1,
            "recipe_name": "Test",
            "tenant_slug": "bakkerij",
            "quantity": 10,
            "piece_weight": Decimal("250"),
            "production_loss": Decimal("0"),
            "bake_loss": Decimal("0"),
            "ingredients": (),
            "components": (),
        }
        defaults.update(overrides)
        return RecipePayload(**defaults)  # type: ignore[arg-type]

    def test_valid(self) -> None:
        p = self._make()
        self.assertEqual(p.quantity, 10)
        self.assertEqual(p.piece_weight, Decimal("250"))

    def test_quantity_zero_accepted(self) -> None:
        """Zero quantity is valid — engine handles gracefully."""
        p = self._make(quantity=0)
        self.assertEqual(p.quantity, 0)

    def test_negative_quantity_accepted(self) -> None:
        p = self._make(quantity=-1)
        self.assertEqual(p.quantity, -1)

    def test_frozen(self) -> None:
        p = self._make()
        with self.assertRaises(AttributeError):
            p.quantity = 99  # type: ignore[misc]


class NutritionValuesTests(SimpleTestCase):
    def _make(self, **overrides: object) -> NutritionValues:
        defaults: dict[str, object] = {
            "energy_kj": Decimal("1000"),
            "fat": Decimal("10.0"),
            "saturated_fat": Decimal("3.00"),
            "carbohydrates": Decimal("50.0"),
            "sugars": Decimal("5.0"),
            "protein": Decimal("8.0"),
            "salt": Decimal("1.20"),
            "is_complete": True,
            "missing_ingredients": (),
        }
        defaults.update(overrides)
        return NutritionValues(**defaults)  # type: ignore[arg-type]

    def test_kcal_derived_from_kj(self) -> None:
        nv = self._make(energy_kj=Decimal("1000"))
        # 1000 / 4.184 = 239.005... → 239.0
        self.assertEqual(nv.energy_kcal, Decimal("239.0"))

    def test_kcal_rounding(self) -> None:
        nv = self._make(energy_kj=Decimal("1046"))
        # 1046 / 4.184 = 250.0477... → 250.0
        self.assertEqual(nv.energy_kcal, Decimal("250.0"))

    def test_kcal_not_in_constructor(self) -> None:
        with self.assertRaises(TypeError):
            NutritionValues(
                energy_kj=Decimal("1000"),
                energy_kcal=Decimal("200"),  # type: ignore[call-arg]
                fat=Decimal("10.0"),
                saturated_fat=Decimal("3.00"),
                carbohydrates=Decimal("50.0"),
                sugars=Decimal("5.0"),
                protein=Decimal("8.0"),
                salt=Decimal("1.20"),
                is_complete=True,
                missing_ingredients=(),
            )

    def test_frozen(self) -> None:
        nv = self._make()
        with self.assertRaises(AttributeError):
            nv.fat = Decimal("99")  # type: ignore[misc]


class IngredientResultTests(SimpleTestCase):
    def test_construct(self) -> None:
        ir = IngredientResult(
            ingredient_name="Tarwebloem",
            ingredient_id=1,
            percentage=Decimal("100"),
            grams=Decimal("1000.00"),
            is_flour=True,
        )
        self.assertEqual(ir.grams, Decimal("1000.00"))
        self.assertIsNone(ir.cost)


class ComponentResultTests(SimpleTestCase):
    def test_construct(self) -> None:
        cr = ComponentResult(
            recipe_name="Voordeeg",
            recipe_id=5,
            role="voorbereiding",
            prep_time_hours=16,
            ingredients=(
                IngredientResult(
                    ingredient_name="Roggemeel",
                    ingredient_id=2,
                    percentage=Decimal("100"),
                    grams=Decimal("500.00"),
                    is_flour=True,
                ),
            ),
            hydration=Decimal("80.0"),
        )
        self.assertEqual(len(cr.ingredients), 1)
        self.assertEqual(cr.depth, 0)


class AllergenReportTests(SimpleTestCase):
    def test_construct(self) -> None:
        report = AllergenReport(
            allergens=(AllergenEntry(code="gluten", label="Gluten", sources=("Tarwebloem",)),),
            missing=("Gist",),
        )
        self.assertEqual(len(report.allergens), 1)
        self.assertEqual(report.allergens[0].code, "gluten")


class IngredientDeclarationTests(SimpleTestCase):
    def test_construct(self) -> None:
        decl = IngredientDeclaration(
            html="<strong>TARWEBLOEM</strong>, water, zout",
            parts=("TARWEBLOEM", "water", "zout"),
        )
        self.assertEqual(len(decl.parts), 3)


class CostReportTests(SimpleTestCase):
    def test_construct(self) -> None:
        cost = CostReport(
            total_cost=Decimal("12.50"),
            cost_per_piece=Decimal("1.25"),
            missing_ingredients=(),
        )
        self.assertEqual(cost.cost_per_piece, Decimal("1.25"))


class CalculationResultTests(SimpleTestCase):
    def test_construct_full(self) -> None:
        result = CalculationResult(
            recipe_name="Liberte",
            tenant_slug="bakkerij",
            quantity=10,
            piece_weight=Decimal("250"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
            total_dough_weight=Decimal("2500.00"),
            total_flour_weight=Decimal("1500.00"),
            expected_yield=Decimal("2500.00"),
            expected_yield_per_piece=Decimal("250.00"),
            components=(),
            hydration=Decimal("66.7"),
            percent_prefermented_flour=Decimal("25.0"),
            allergens=AllergenReport(allergens=(), missing=()),
            nutrition_per_100g=NutritionValues(
                energy_kj=Decimal("1000"),
                fat=Decimal("10.0"),
                saturated_fat=Decimal("3.00"),
                carbohydrates=Decimal("50.0"),
                sugars=Decimal("5.0"),
                protein=Decimal("8.0"),
                salt=Decimal("1.20"),
                is_complete=True,
                missing_ingredients=(),
            ),
            nutrition_per_piece=None,
            ingredient_declaration=IngredientDeclaration(html="", parts=()),
            cost=None,
        )
        self.assertEqual(result.recipe_name, "Liberte")
        self.assertIsNone(result.cost)

    def test_frozen(self) -> None:
        result = CalculationResult(
            recipe_name="Test",
            tenant_slug="t",
            quantity=1,
            piece_weight=Decimal("100"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
            total_dough_weight=Decimal("100"),
            total_flour_weight=Decimal("60"),
            expected_yield=Decimal("100"),
            expected_yield_per_piece=Decimal("100"),
            components=(),
            hydration=None,
            percent_prefermented_flour=None,
            allergens=AllergenReport(allergens=(), missing=()),
            nutrition_per_100g=NutritionValues(
                energy_kj=Decimal("0"),
                fat=Decimal("0"),
                saturated_fat=Decimal("0"),
                carbohydrates=Decimal("0"),
                sugars=Decimal("0"),
                protein=Decimal("0"),
                salt=Decimal("0"),
                is_complete=False,
                missing_ingredients=(),
            ),
            nutrition_per_piece=None,
            ingredient_declaration=IngredientDeclaration(html="", parts=()),
            cost=None,
        )
        with self.assertRaises(AttributeError):
            result.quantity = 99  # type: ignore[misc]


class ErrorClassTests(SimpleTestCase):
    def test_calculation_error_is_value_error(self) -> None:
        self.assertTrue(issubclass(CalculationError, ValueError))

    def test_recipe_validation_error_is_value_error(self) -> None:
        self.assertTrue(issubclass(RecipeValidationError, ValueError))

    def test_calculation_error_with_message(self) -> None:
        err = CalculationError("Circular reference detected")
        self.assertEqual(str(err), "Circular reference detected")
