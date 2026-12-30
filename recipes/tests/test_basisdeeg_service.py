"""Tests for basisdeeg link/ontkoppel service functions."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.recipe_basisdeeg import link_basisdeeg, ontkoppel_basisdeeg
from recipes.services.recipe_calc import calculate


class BasisdeegServiceTests(MadeFlowTestCase):
    """Tests for link_basisdeeg() and ontkoppel_basisdeeg()."""

    def setUp(self) -> None:
        super().setUp()

        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.havervlokken = Ingredient.objects.create(
            tenant=self.tenant,
            name="Havervlokken",
            category="overig",
        )

        # Desem (voorbereiding, 16h)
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

        # Basisdeeg: Spelt Volkoren Deeg (met desem voorbereiding)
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

        # Soaker (afwerking)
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

        # Empty wrapper (no ingredients, no compositions)
        self.wrapper = Recipe.objects.create(
            tenant=self.tenant,
            name="Stokbrood",
            final_weight=Decimal("900"),
        )

    # --- link_basisdeeg tests ---

    def test_link_happy_path(self) -> None:
        """link_basisdeeg creates a RecipeComposition with role=basisdeeg."""
        comp = link_basisdeeg(
            recipe=self.wrapper,
            source_recipe=self.spelt_deeg,
            user=self.user,
        )
        self.assertEqual(comp.parent_recipe, self.wrapper)
        self.assertEqual(comp.child_recipe, self.spelt_deeg)
        self.assertEqual(comp.role, ComponentRole.BASISDEEG)
        self.assertEqual(comp.percentage, Decimal("100"))

    def test_link_custom_percentage(self) -> None:
        """link_basisdeeg accepts a custom component_percentage."""
        comp = link_basisdeeg(
            recipe=self.wrapper,
            source_recipe=self.spelt_deeg,
            component_percentage=Decimal("90"),
            user=self.user,
        )
        self.assertEqual(comp.percentage, Decimal("90"))

    def test_link_already_has_basisdeeg_fails(self) -> None:
        """link_basisdeeg raises ValidationError if recipe already has a basisdeeg."""
        link_basisdeeg(recipe=self.wrapper, source_recipe=self.spelt_deeg, user=self.user)

        ander_deeg = Recipe.objects.create(
            tenant=self.tenant,
            name="Ander Deeg",
            final_weight=Decimal("800"),
        )
        with self.assertRaises(ValidationError) as ctx:
            link_basisdeeg(recipe=self.wrapper, source_recipe=ander_deeg, user=self.user)
        self.assertIn("basisdeeg", str(ctx.exception).lower())

    def test_link_circular_reference_fails(self) -> None:
        """link_basisdeeg raises ValidationError for circular references."""
        link_basisdeeg(recipe=self.wrapper, source_recipe=self.spelt_deeg, user=self.user)
        with self.assertRaises(ValidationError):
            link_basisdeeg(recipe=self.spelt_deeg, source_recipe=self.wrapper, user=self.user)

    def test_link_self_reference_fails(self) -> None:
        """link_basisdeeg raises ValidationError when linking to self."""
        with self.assertRaises(ValidationError):
            link_basisdeeg(recipe=self.wrapper, source_recipe=self.wrapper, user=self.user)

    def test_link_calculation_works(self) -> None:
        """After linking, calculate() on the wrapper matches the standalone."""
        link_basisdeeg(recipe=self.wrapper, source_recipe=self.spelt_deeg, user=self.user)

        wrapper_result = calculate(recipe=self.wrapper, quantity=10, stuksgewicht=Decimal("900"))
        standalone_result = calculate(
            recipe=self.spelt_deeg, quantity=10, stuksgewicht=Decimal("900")
        )

        self.assertEqual(wrapper_result.total_dough_weight, standalone_result.total_dough_weight)
        self.assertEqual(
            wrapper_result.totals_per_ingredient, standalone_result.totals_per_ingredient
        )

    # --- ontkoppel_basisdeeg tests ---

    def test_ontkoppel_100pct_doorrekening_identiek(self) -> None:
        """Ontkoppeling at 100% produces identical calculation result."""
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper,
            child_recipe=self.spelt_deeg,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("100"),
            display_order=0,
        )

        result_before = calculate(recipe=self.wrapper, quantity=10, stuksgewicht=Decimal("900"))
        ontkoppel_basisdeeg(recipe=self.wrapper, user=self.user)

        self.assertFalse(self.wrapper.components.filter(role=ComponentRole.BASISDEEG).exists())

        result_after = calculate(recipe=self.wrapper, quantity=10, stuksgewicht=Decimal("900"))
        self.assertEqual(result_before.total_dough_weight, result_after.total_dough_weight)
        self.assertEqual(result_before.totals_per_ingredient, result_after.totals_per_ingredient)

    def test_ontkoppel_90pct_doorrekening_identiek(self) -> None:
        """Ontkoppeling at 90% basisdeeg + 10% soaker produces identical result."""
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper,
            child_recipe=self.spelt_deeg,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("90"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper,
            child_recipe=self.soaker,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("10"),
            display_order=1,
        )

        result_before = calculate(recipe=self.wrapper, quantity=10, stuksgewicht=Decimal("900"))
        ontkoppel_basisdeeg(recipe=self.wrapper, user=self.user)

        self.assertFalse(self.wrapper.components.filter(role=ComponentRole.BASISDEEG).exists())
        self.assertTrue(self.wrapper.components.filter(child_recipe=self.soaker).exists())

        result_after = calculate(recipe=self.wrapper, quantity=10, stuksgewicht=Decimal("900"))
        self.assertEqual(result_before.total_dough_weight, result_after.total_dough_weight)
        self.assertEqual(result_before.totals_per_ingredient, result_after.totals_per_ingredient)

    def test_ontkoppel_source_unchanged(self) -> None:
        """Ontkoppeling does not modify the source recipe."""
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper,
            child_recipe=self.spelt_deeg,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("100"),
            display_order=0,
        )

        source_ings_before = list(
            self.spelt_deeg.recipe_ingredients.values_list("ingredient__name", "percentage")
        )
        source_comps_before = list(
            self.spelt_deeg.components.values_list("child_recipe__name", "percentage")
        )

        ontkoppel_basisdeeg(recipe=self.wrapper, user=self.user)

        source_ings_after = list(
            self.spelt_deeg.recipe_ingredients.values_list("ingredient__name", "percentage")
        )
        source_comps_after = list(
            self.spelt_deeg.components.values_list("child_recipe__name", "percentage")
        )
        self.assertEqual(source_ings_before, source_ings_after)
        self.assertEqual(source_comps_before, source_comps_after)

    def test_ontkoppel_voorbereidingen_are_copies(self) -> None:
        """Duplicated voorbereidingen are new Recipe objects, not the originals."""
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper,
            child_recipe=self.spelt_deeg,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("100"),
            display_order=0,
        )

        ontkoppel_basisdeeg(recipe=self.wrapper, user=self.user)

        voorbereidingen = self.wrapper.components.filter(role=ComponentRole.VOORBEREIDING)
        self.assertEqual(voorbereidingen.count(), 1)

        kopie = voorbereidingen.first()
        assert kopie is not None
        self.assertNotEqual(kopie.child_recipe.id, self.desem.id)
        self.assertIn("Desem", kopie.child_recipe.name)

        kopie_ings = set(
            kopie.child_recipe.recipe_ingredients.values_list("ingredient__name", flat=True)
        )
        self.assertEqual(kopie_ings, {"Tarwebloem", "Water / H2O"})

    def test_ontkoppel_rest_gewicht_met_pct_extra_round_trip(self) -> None:
        """T2 (wrapper-extra-percentage COMMIT_6): een rest-gewicht-basisdeeg (pct=None) met
        een verdringende extra als PERCENTAGE is omkeerbaar - ontkoppel verandert de getallen
        niet, op qty 1 EN qty 5 (schaalt mee)."""
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper,
            child_recipe=self.spelt_deeg,
            role=ComponentRole.BASISDEEG,
            percentage=None,  # rest-gewicht
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper,
            child_recipe=self.soaker,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("10"),  # extra als % van de hoofddeeg-bloem (schaalt mee)
            display_order=1,
        )
        before1 = calculate(recipe=self.wrapper, quantity=1, stuksgewicht=Decimal("900"))
        before5 = calculate(recipe=self.wrapper, quantity=5, stuksgewicht=Decimal("900"))

        ontkoppel_basisdeeg(recipe=self.wrapper, user=self.user)
        self.assertFalse(self.wrapper.components.filter(role=ComponentRole.BASISDEEG).exists())

        after1 = calculate(recipe=self.wrapper, quantity=1, stuksgewicht=Decimal("900"))
        after5 = calculate(recipe=self.wrapper, quantity=5, stuksgewicht=Decimal("900"))
        # Reversibel: per ingredient identieke grammen op beide schalen (incl. de extra),
        # binnen cent-afronding (borrow-pad vs gematerialiseerd pad ronden iets anders).
        for before, after in ((before1, after1), (before5, after5)):
            self.assertEqual(set(before.totals_per_ingredient), set(after.totals_per_ingredient))
            for naam, grams in before.totals_per_ingredient.items():
                self.assertAlmostEqual(
                    after.totals_per_ingredient[naam], grams, delta=Decimal("0.05")
                )

    def test_ontkoppel_no_basisdeeg_fails(self) -> None:
        """ontkoppel_basisdeeg raises ValidationError if no basisdeeg link exists."""
        RecipeIngredient.objects.create(
            recipe=self.wrapper,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        with self.assertRaises(ValidationError):
            ontkoppel_basisdeeg(recipe=self.wrapper, user=self.user)
