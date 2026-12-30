"""Tests for basisdeeg (shared base dough) calculation support."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.recipe_allergens import get_all_nested_compositions
from recipes.services.recipe_calc import calculate


class BasisdeegCalculationTests(MadeFlowTestCase):
    """Tests for wrapper recipes with basisdeeg compositions."""

    def setUp(self) -> None:
        super().setUp()

        # Ingredients (use seeded ingredients)
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.havervlokken = Ingredient.objects.create(
            tenant=self.tenant,
            name="Havervlokken",
            category="overig",
        )

        # Recipe: Desem (voorbereiding, 16h)
        self.desem = Recipe.objects.create(
            tenant=self.tenant,
            name="Desem",
            final_weight=Decimal("100"),
            prep_time_hours=16,
        )
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.water,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

        # Recipe: Spelt Volkoren Deeg (het basisdeeg)
        # 100% tarwebloem, 65% water, 2% zout, 20% desem
        self.spelt_deeg = Recipe.objects.create(
            tenant=self.tenant,
            name="Spelt Volkoren Deeg",
            final_weight=Decimal("900"),
        )
        RecipeIngredient.objects.create(
            recipe=self.spelt_deeg,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.spelt_deeg,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.spelt_deeg,
            ingredient=self.zout,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.spelt_deeg,
            child_recipe=self.desem,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("20"),
            display_order=0,
        )

        # Recipe: Soaker (afwerking, 8h)
        self.soaker = Recipe.objects.create(
            tenant=self.tenant,
            name="Soaker",
            final_weight=Decimal("200"),
            prep_time_hours=8,
        )
        RecipeIngredient.objects.create(
            recipe=self.soaker,
            ingredient=self.havervlokken,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=False,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.soaker,
            ingredient=self.water,
            percentage=Decimal("150"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

        # Recipe: Brood 1 Wrapper (NO own ingredients, only basisdeeg 100%)
        self.brood1 = Recipe.objects.create(
            tenant=self.tenant,
            name="Brood 1",
            final_weight=Decimal("900"),
        )
        RecipeComposition.objects.create(
            parent_recipe=self.brood1,
            child_recipe=self.spelt_deeg,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("100"),
            display_order=0,
        )

        # Recipe: Brood 2 Wrapper (NO own ingredients, 90% basisdeeg + 10% soaker)
        self.brood2 = Recipe.objects.create(
            tenant=self.tenant,
            name="Brood 2",
            final_weight=Decimal("900"),
        )
        RecipeComposition.objects.create(
            parent_recipe=self.brood2,
            child_recipe=self.spelt_deeg,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("90"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.brood2,
            child_recipe=self.soaker,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("10"),
            display_order=1,
        )

    def test_wrapper_only_basisdeeg_equals_standalone(self) -> None:
        """Wrapper with 100% basisdeeg gives same ingredients as standalone."""
        quantity = 10
        final_weight = Decimal("900")

        wrapper_result = calculate(
            recipe=self.brood1,
            quantity=quantity,
            stuksgewicht=final_weight,
        )
        standalone_result = calculate(
            recipe=self.spelt_deeg,
            quantity=quantity,
            stuksgewicht=final_weight,
        )

        # Same ingredient totals
        self.assertEqual(
            wrapper_result.totals_per_ingredient,
            standalone_result.totals_per_ingredient,
        )
        # Same total dough weight
        self.assertEqual(
            wrapper_result.total_dough_weight,
            standalone_result.total_dough_weight,
        )
        # Same total flour weight
        self.assertEqual(
            wrapper_result.total_flour_weight,
            standalone_result.total_flour_weight,
        )

    def test_wrapper_basisdeeg_plus_soaker(self) -> None:
        """Wrapper with 90% basisdeeg + 10% soaker distributes correctly."""
        result = calculate(
            recipe=self.brood2,
            quantity=10,
            stuksgewicht=Decimal("900"),
        )

        # Should have components: wrapper root, spelt deeg, desem, soaker
        self.assertGreaterEqual(len(result.components), 4)

        # Find basisdeeg and soaker components
        basisdeeg_comp = next((c for c in result.components if c.role == "basisdeeg"), None)
        soaker_comp = next((c for c in result.components if c.role == "afwerking"), None)
        self.assertIsNotNone(basisdeeg_comp)
        self.assertIsNotNone(soaker_comp)
        assert basisdeeg_comp is not None
        assert soaker_comp is not None

        # Both should have ingredients
        self.assertTrue(len(basisdeeg_comp.ingredients) > 0)
        self.assertTrue(len(soaker_comp.ingredients) > 0)

        # Soaker should have havervlokken and water
        soaker_names = {ir.ingredient_name for ir in soaker_comp.ingredients}
        self.assertIn("Havervlokken", soaker_names)
        self.assertIn("Water / H2O", soaker_names)

        # Total ingredient grams ≈ total_dough_weight (rounding tolerance)
        total_grams = sum(ir.grams for c in result.components for ir in c.ingredients)
        self.assertAlmostEqual(
            float(total_grams),
            float(result.total_dough_weight),
            delta=1.0,
        )

    def test_basisdeeg_components_in_result(self) -> None:
        """Verify component roles in CalculationResult for wrapper recipes."""
        # Brood 1: wrapper + basisdeeg + desem
        result1 = calculate(
            recipe=self.brood1,
            quantity=10,
            stuksgewicht=Decimal("900"),
        )
        roles1 = [c.role for c in result1.components]
        self.assertIn(None, roles1)  # wrapper root
        self.assertIn("basisdeeg", roles1)
        self.assertIn("voorbereiding", roles1)

        # Brood 2: wrapper + basisdeeg + desem + afwerking
        result2 = calculate(
            recipe=self.brood2,
            quantity=10,
            stuksgewicht=Decimal("900"),
        )
        roles2 = [c.role for c in result2.components]
        self.assertIn(None, roles2)
        self.assertIn("basisdeeg", roles2)
        self.assertIn("voorbereiding", roles2)
        self.assertIn("afwerking", roles2)

    def test_ppf_excludes_basisdeeg_flour(self) -> None:
        """percent_prefermented_flour counts only voorbereiding flour, not basisdeeg."""
        wrapper_result = calculate(
            recipe=self.brood1,
            quantity=10,
            stuksgewicht=Decimal("900"),
        )
        standalone_result = calculate(
            recipe=self.spelt_deeg,
            quantity=10,
            stuksgewicht=Decimal("900"),
        )

        # PPF should be present (desem has flour)
        self.assertIsNotNone(wrapper_result.percent_prefermented_flour)
        self.assertIsNotNone(standalone_result.percent_prefermented_flour)

        # PPF should match: basisdeeg flour is NOT counted as prefermented
        self.assertEqual(
            wrapper_result.percent_prefermented_flour,
            standalone_result.percent_prefermented_flour,
        )

        # PPF > 0 (desem contributes flour via voorbereiding role)
        assert wrapper_result.percent_prefermented_flour is not None
        self.assertGreater(wrapper_result.percent_prefermented_flour, Decimal("0"))

    def test_existing_recipes_unchanged(self) -> None:
        """Normal composed recipe (without basisdeeg) still calculates correctly."""
        result = calculate(
            recipe=self.spelt_deeg,
            quantity=10,
            stuksgewicht=Decimal("900"),
        )

        # Components: root (spelt deeg) + desem
        self.assertEqual(len(result.components), 2)

        root = result.components[0]
        self.assertIsNone(root.role)
        self.assertEqual(root.recipe_name, "Spelt Volkoren Deeg")
        self.assertTrue(len(root.ingredients) > 0)

        desem = result.components[1]
        self.assertEqual(desem.role, "voorbereiding")
        self.assertEqual(desem.recipe_name, "Desem")

        # All expected ingredients present
        self.assertIn("Tarwebloem", result.totals_per_ingredient)
        self.assertIn("Water / H2O", result.totals_per_ingredient)
        self.assertIn("Zout", result.totals_per_ingredient)

        # Flour and PPF > 0
        self.assertGreater(result.total_flour_weight, Decimal("0"))
        self.assertIsNotNone(result.percent_prefermented_flour)

    def test_nested_compositions_returns_raw_amounts(self) -> None:
        """get_all_nested_compositions returns raw (unscaled) amount_grams."""
        # Set explicit amount_grams on desem ingredients so we can verify
        desem_ings = self.desem.recipe_ingredients.order_by("display_order")
        desem_ings.filter(ingredient=self.tarwebloem).update(amount_grams=Decimal("50"))
        desem_ings.filter(ingredient=self.water).update(amount_grams=Decimal("50"))

        # Set amount_grams on spelt_deeg composition pointing to desem
        comp = RecipeComposition.objects.get(parent_recipe=self.spelt_deeg, child_recipe=self.desem)
        comp.amount_grams = Decimal("200")  # Different from desem total (100)
        comp.save()

        # Call from brood1 (3-level: brood1 → spelt_deeg → desem)
        nested = get_all_nested_compositions(self.brood1.id)

        # Find the desem entry (depth > 0)
        desem_entry = next((n for n in nested if n.recipe_name == "Desem"), None)
        self.assertIsNotNone(desem_entry)
        assert desem_entry is not None

        # amount_grams should be RAW (50, 50), NOT scaled by any factor
        for ing in desem_entry.ingredients:
            self.assertEqual(
                ing["amount_grams"],
                50.0,
                f"{ing['name']} should have raw amount_grams=50, " f"got {ing['amount_grams']}",
            )

        # Verify scale_factor still exists (not removed)
        self.assertIsNotNone(desem_entry.scale_factor)
