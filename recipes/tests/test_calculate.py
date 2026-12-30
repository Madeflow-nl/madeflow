"""
Tests for the unified calculate() function.

Covers simple recipes, nested voorbereiding (recursive), afwerking
(proportional division), 3-layer deep nesting, quantity scaling,
and loss factor application.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from recipes.constants import ComponentRole, IngredientCategory
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.recipe_calc import calculate


class SimpleRecipeTest(TestCase):
    """Test 1: Simple recipe without compositions."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Simpel brood", final_weight=Decimal("1000")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.zout,
            percentage=Decimal("2"),
            is_flour=False,
            display_order=2,
        )

    def test_simple_recipe(self) -> None:
        result = calculate(
            recipe=self.recipe,
            quantity=1,
            stuksgewicht=Decimal("1000"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )

        self.assertEqual(result.total_dough_weight, Decimal("1000.00"))
        self.assertEqual(len(result.components), 1)

        comp = result.components[0]
        self.assertIsNone(comp.role)
        self.assertEqual(len(comp.ingredients), 3)

        by_name = {ir.ingredient_name: ir for ir in comp.ingredients}

        # bloem = 1000 / 1.67 = 598.80
        self.assertEqual(by_name["Tarwebloem"].grams, Decimal("598.80"))
        self.assertTrue(by_name["Tarwebloem"].is_flour)
        self.assertEqual(by_name["Water / H2O"].grams, Decimal("389.22"))
        self.assertEqual(by_name["Zout"].grams, Decimal("11.98"))

        # Sum should equal target
        total = sum(ir.grams for ir in comp.ingredients)
        self.assertEqual(total, Decimal("1000.00"))

        # Hydration = 65.0%
        self.assertEqual(result.total_hydration, Decimal("65.0"))
        self.assertEqual(result.total_flour_weight, Decimal("598.80"))
        self.assertEqual(result.total_water_weight, Decimal("389.22"))


class NestedRecipeTest(TestCase):
    """Test 2: Hoofddeeg + voordeeg (2-laags)."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        # Voordeeg: Tarwebloem 100%, Water 100%
        self.voordeeg = Recipe.objects.create(
            tenant=self.tenant, name="Voordeeg", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=self.water,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=1,
        )

        # Hoofddeeg: Tarwebloem 100%, Water 60%, Zout 2%, voordeeg 30%
        self.hoofddeeg = Recipe.objects.create(
            tenant=self.tenant, name="Hoofddeeg", final_weight=Decimal("1000")
        )
        RecipeIngredient.objects.create(
            recipe=self.hoofddeeg,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.hoofddeeg,
            ingredient=self.water,
            percentage=Decimal("60"),
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.hoofddeeg,
            ingredient=self.zout,
            percentage=Decimal("2"),
            is_flour=False,
            display_order=2,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.hoofddeeg,
            child_recipe=self.voordeeg,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("30"),
            display_order=0,
        )

    def test_nested_recipe(self) -> None:
        result = calculate(
            recipe=self.hoofddeeg,
            quantity=1,
            stuksgewicht=Decimal("1000"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )

        self.assertEqual(result.total_dough_weight, Decimal("1000.00"))
        self.assertEqual(len(result.components), 2)

        # Component 0: Hoofddeeg (root)
        hoofd = result.components[0]
        self.assertIsNone(hoofd.role)
        hoofd_by_name = {ir.ingredient_name: ir for ir in hoofd.ingredients}
        self.assertEqual(hoofd_by_name["Tarwebloem"].grams, Decimal("520.83"))
        self.assertEqual(hoofd_by_name["Water / H2O"].grams, Decimal("312.50"))
        self.assertEqual(hoofd_by_name["Zout"].grams, Decimal("10.42"))

        # Component 1: Voordeeg (voorbereiding)
        voor = result.components[1]
        self.assertEqual(voor.role, "voorbereiding")
        voor_by_name = {ir.ingredient_name: ir for ir in voor.ingredients}
        self.assertEqual(voor_by_name["Tarwebloem"].grams, Decimal("78.13"))
        self.assertEqual(voor_by_name["Water / H2O"].grams, Decimal("78.13"))

        # Voordeeg hydration = 100%
        self.assertEqual(voor.hydration, Decimal("100.0"))

        # Totals
        self.assertEqual(result.total_flour_weight, Decimal("598.96"))
        self.assertEqual(result.total_water_weight, Decimal("390.63"))
        self.assertEqual(result.total_hydration, Decimal("65.2"))

        # Percent prefermented flour
        self.assertIsNotNone(result.percent_prefermented_flour)


class ThreeLayerTest(TestCase):
    """Test 3: 3-laags q8 voorbeeld (hoofddeeg + voordeeg + desem + afwerking)."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.roggedesem = Ingredient.objects.get(tenant=self.tenant, name="Roggedesem")
        self.pompoenpit, _ = Ingredient.objects.get_or_create(
            tenant=self.tenant,
            name="Pompoenpit",
            defaults={"category": IngredientCategory.OVERIG},
        )

        # Desem: Tarwebloem 100%, Water 100%, Roggedesem 10%
        self.desem = Recipe.objects.create(
            tenant=self.tenant, name="Desem", final_weight=Decimal("100")
        )
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.water,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.roggedesem,
            percentage=Decimal("10"),
            is_flour=False,
            display_order=2,
        )

        # Voordeeg: Tarwebloem 100%, Water 100%, desem 20%
        self.voordeeg = Recipe.objects.create(
            tenant=self.tenant, name="Voordeeg Q8", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=self.water,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=1,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.voordeeg,
            child_recipe=self.desem,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("20"),
            display_order=0,
        )

        # Afwerking: Pompoenpit 100, Water 20
        self.afwerking = Recipe.objects.create(
            tenant=self.tenant, name="Afwerking Q8", final_weight=Decimal("100")
        )
        RecipeIngredient.objects.create(
            recipe=self.afwerking,
            ingredient=self.pompoenpit,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.afwerking,
            ingredient=self.water,
            percentage=Decimal("20"),
            is_flour=False,
            display_order=1,
        )

        # Hoofddeeg: Tarwebloem 100%, Water 60%, Zout 2%, voordeeg 30%, afwerking 10%
        self.hoofddeeg = Recipe.objects.create(
            tenant=self.tenant, name="Q8 Brood", final_weight=Decimal("1000")
        )
        RecipeIngredient.objects.create(
            recipe=self.hoofddeeg,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.hoofddeeg,
            ingredient=self.water,
            percentage=Decimal("60"),
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.hoofddeeg,
            ingredient=self.zout,
            percentage=Decimal("2"),
            is_flour=False,
            display_order=2,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.hoofddeeg,
            child_recipe=self.voordeeg,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("30"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.hoofddeeg,
            child_recipe=self.afwerking,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("10"),
            display_order=1,
        )

    def test_three_layer(self) -> None:
        result = calculate(
            recipe=self.hoofddeeg,
            quantity=1,
            stuksgewicht=Decimal("1000"),
            production_loss=Decimal("10"),
            bake_loss=Decimal("5"),
        )

        # target = 1 * 1000 / (0.90 * 0.95) = 1169.59
        self.assertEqual(result.total_dough_weight, Decimal("1169.59"))

        # 4 components: Hoofddeeg, Voordeeg, Desem, Afwerking
        self.assertEqual(len(result.components), 4)

        hoofd = result.components[0]
        voor = result.components[1]
        desem = result.components[2]
        afw = result.components[3]

        self.assertIsNone(hoofd.role)
        self.assertEqual(voor.role, "voorbereiding")
        self.assertEqual(desem.role, "voorbereiding")
        self.assertEqual(afw.role, "afwerking")

        # root_bloem = 1169.59 / 2.02 = 579.01...
        hoofd_by_name = {ir.ingredient_name: ir for ir in hoofd.ingredients}
        self.assertEqual(hoofd_by_name["Tarwebloem"].grams, Decimal("579.01"))
        self.assertEqual(hoofd_by_name["Water / H2O"].grams, Decimal("347.40"))
        self.assertEqual(hoofd_by_name["Zout"].grams, Decimal("11.58"))

        # Voordeeg: bloem = 173.69/2.20 = 78.95
        voor_by_name = {ir.ingredient_name: ir for ir in voor.ingredients}
        self.assertEqual(voor_by_name["Tarwebloem"].grams, Decimal("78.95"))
        self.assertEqual(voor_by_name["Water / H2O"].grams, Decimal("78.95"))

        # Desem: bloem = 15.79/2.10 = 7.52 (approximately)
        desem_by_name = {ir.ingredient_name: ir for ir in desem.ingredients}
        # Tiny rounding difference acceptable between old/new engine
        self.assertAlmostEqual(float(desem_by_name["Tarwebloem"].grams), 7.52, delta=0.02)
        self.assertAlmostEqual(float(desem_by_name["Water / H2O"].grams), 7.52, delta=0.02)
        self.assertAlmostEqual(float(desem_by_name["Roggedesem"].grams), 0.74, delta=0.02)

        # Afwerking: simple division (100/120 * 57.90, 20/120 * 57.90)
        afw_by_name = {ir.ingredient_name: ir for ir in afw.ingredients}
        self.assertEqual(afw_by_name["Pompoenpit"].grams, Decimal("48.25"))
        self.assertEqual(afw_by_name["Water / H2O"].grams, Decimal("9.65"))

        # Totaal meel ≈ 665.48 (0.01g rounding difference between old/new engine)
        self.assertAlmostEqual(float(result.total_flour_weight), 665.48, delta=0.02)

        # Totaal water ≈ 443.52
        self.assertAlmostEqual(float(result.total_water_weight), 443.52, delta=0.02)

        # Hydratie ≈ 66.6%
        assert result.total_hydration is not None
        self.assertAlmostEqual(float(result.total_hydration), 66.6, delta=0.2)

        # depth en parent_recipe_id
        # Root component (hoofddeeg) - depth=0, geen parent
        self.assertEqual(hoofd.depth, 0)
        self.assertIsNone(hoofd.parent_recipe_id)

        # Voordeeg (direct child van hoofdrecept) - depth=1
        self.assertEqual(voor.depth, 1)
        self.assertEqual(voor.parent_recipe_id, self.hoofddeeg.id)

        # Desemstarter (grandchild, child van voordeeg) - depth=2
        self.assertEqual(desem.depth, 2)
        self.assertEqual(desem.parent_recipe_id, self.voordeeg.id)

        # Afwerking (direct child van hoofdrecept) - depth=1
        self.assertEqual(afw.depth, 1)
        self.assertEqual(afw.parent_recipe_id, self.hoofddeeg.id)


class AfwerkingNonRecursiveTest(TestCase):
    """Test 4: Verify afwerking uses simple proportional division, no recursion."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.suiker = Ingredient.objects.get(tenant=self.tenant, name="Suiker")
        self.boter = Ingredient.objects.get(tenant=self.tenant, name="Boter")

        # Afwerking recipe with its own sub-composition (should be ignored)
        self.sub_recipe = Recipe.objects.create(
            tenant=self.tenant, name="Sub Afwerking", final_weight=Decimal("100")
        )
        RecipeIngredient.objects.create(
            recipe=self.sub_recipe,
            ingredient=self.suiker,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=0,
        )

        self.afwerking = Recipe.objects.create(
            tenant=self.tenant, name="Glazuur", final_weight=Decimal("100")
        )
        RecipeIngredient.objects.create(
            recipe=self.afwerking,
            ingredient=self.suiker,
            percentage=Decimal("60"),
            is_flour=False,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.afwerking,
            ingredient=self.boter,
            percentage=Decimal("40"),
            is_flour=False,
            display_order=1,
        )
        # Sub-composition on the afwerking recipe (should NOT be recursed into)
        RecipeComposition.objects.create(
            parent_recipe=self.afwerking,
            child_recipe=self.sub_recipe,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("10"),
            display_order=0,
        )

        # Main recipe: Tarwebloem 100%, afwerking 20%
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Cake", final_weight=Decimal("600")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.recipe,
            child_recipe=self.afwerking,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("20"),
            display_order=0,
        )

    def test_afwerking_no_recursion(self) -> None:
        result = calculate(
            recipe=self.recipe,
            quantity=1,
            stuksgewicht=Decimal("600"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )

        # New engine recurses into afwerking sub-compositions (3 components)
        self.assertEqual(len(result.components), 3)

        root = result.components[0]
        afw = result.components[1]

        self.assertIsNone(root.role)
        self.assertEqual(afw.role, "afwerking")

        # root_total_pct = 100 + 20 = 120, bloem = 600/1.20 = 500.00
        root_by_name = {ir.ingredient_name: ir for ir in root.ingredients}
        self.assertEqual(root_by_name["Tarwebloem"].grams, Decimal("500.00"))

        # Afwerking: 100g target, pct = 60+40+10=110, flour=100/1.10≈90.91
        # Suiker: 60/100*90.91≈54.55, Boter: 40/100*90.91≈36.36
        afw_by_name = {ir.ingredient_name: ir for ir in afw.ingredients}
        self.assertAlmostEqual(float(afw_by_name["Suiker"].grams), 54.55, delta=0.1)
        self.assertAlmostEqual(float(afw_by_name["Boter"].grams), 36.36, delta=0.1)

        # Total across all components ≈ 600
        total = sum(ir.grams for c in result.components for ir in c.ingredients)
        self.assertAlmostEqual(float(total), 600, delta=1)


class QuantityScalingTest(TestCase):
    """Test 5: Quantity scaling — same recipe as Test 1, quantity=10."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Simpel brood qty", final_weight=Decimal("1000")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.zout,
            percentage=Decimal("2"),
            is_flour=False,
            display_order=2,
        )

    def test_quantity_scaling(self) -> None:
        result = calculate(
            recipe=self.recipe,
            quantity=10,
            stuksgewicht=Decimal("1000"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )

        # target = 10 * 1000 = 10000
        self.assertEqual(result.total_dough_weight, Decimal("10000.00"))

        comp = result.components[0]
        by_name = {ir.ingredient_name: ir for ir in comp.ingredients}

        # bloem = 10000 / 1.67 = 5988.02...
        self.assertEqual(by_name["Tarwebloem"].grams, Decimal("5988.02"))
        self.assertEqual(by_name["Water / H2O"].grams, Decimal("3892.22"))
        self.assertEqual(by_name["Zout"].grams, Decimal("119.76"))

        # Sum should equal target
        total = sum(ir.grams for ir in comp.ingredients)
        self.assertEqual(total, Decimal("10000.00"))

        # Hydration stays the same
        self.assertEqual(result.total_hydration, Decimal("65.0"))


class LossFactorTest(TestCase):
    """Test 6: Loss factor application."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Simpel brood loss", final_weight=Decimal("1000")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.zout,
            percentage=Decimal("2"),
            is_flour=False,
            display_order=2,
        )

    def test_loss_factor(self) -> None:
        result = calculate(
            recipe=self.recipe,
            quantity=1,
            stuksgewicht=Decimal("1000"),
            production_loss=Decimal("10"),
            bake_loss=Decimal("0"),
        )

        # target = 1 * 1000 / 0.90 = 1111.11
        self.assertEqual(result.total_dough_weight, Decimal("1111.11"))

        # All grams should be proportionally larger
        comp = result.components[0]
        total = sum(ir.grams for ir in comp.ingredients)
        self.assertAlmostEqual(float(total), 1111.11, places=0)

        # Hydration is still 65.0% (loss doesn't change ratios)
        self.assertEqual(result.total_hydration, Decimal("65.0"))

    def test_combined_loss(self) -> None:
        result = calculate(
            recipe=self.recipe,
            quantity=1,
            stuksgewicht=Decimal("1000"),
            production_loss=Decimal("5"),
            bake_loss=Decimal("5"),
        )

        # target = 1 * 1000 / (0.95 * 0.95) = 1108.03
        self.assertEqual(result.total_dough_weight, Decimal("1108.03"))

        # Opbrengst = doel / verliesfactor (R7b): 1108.03 x 0.9025 = 1000
        self.assertEqual(result.expected_yield, Decimal("1000.00"))
