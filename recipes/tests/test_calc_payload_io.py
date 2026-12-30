"""Tests for recipes.services.calc.payload_io — DB to payload conversion."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.engine import calculate_components
from recipes.services.calc.payload_io import build_payload_from_recipe


class BuildPayloadBasicTests(MadeFlowTestCase):
    """Build payload from a simple recipe with ingredients."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant,
            name="TestBloem",
            category="bloem",
            allergens=["gluten (tarwe)"],
            allergen_free=False,
            energy_kj=Decimal("1460"),
            fat=Decimal("1.1"),
            saturated_fat=Decimal("0.2"),
            carbohydrates=Decimal("72.0"),
            sugars=Decimal("1.0"),
            protein=Decimal("10.0"),
            salt=Decimal("0.01"),
            cost_per_kg=Decimal("0.80"),
        )
        self.water = Ingredient.objects.create(
            tenant=self.tenant,
            name="TestWater",
            category="vloeistof",
            allergens=[],
            allergen_free=True,
        )
        self.recipe = Recipe.objects.create(tenant=self.tenant, name="Testbrood", input_mode="pct")
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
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

    def test_payload_fields(self) -> None:
        payload = build_payload_from_recipe(self.recipe, quantity=10, piece_weight=Decimal("500"))
        self.assertEqual(payload.recipe_id, self.recipe.pk)
        self.assertEqual(payload.recipe_name, "Testbrood")
        self.assertEqual(payload.tenant_slug, self.tenant.slug)
        self.assertEqual(payload.quantity, 10)
        self.assertEqual(payload.piece_weight, Decimal("500"))
        self.assertEqual(payload.production_loss, Decimal("0"))
        self.assertEqual(payload.bake_loss, Decimal("0"))
        self.assertEqual(len(payload.ingredients), 2)
        self.assertEqual(len(payload.components), 0)

    def test_ingredient_payload_fields(self) -> None:
        payload = build_payload_from_recipe(self.recipe, quantity=1, piece_weight=Decimal("1000"))
        bloem = payload.ingredients[0]
        self.assertEqual(bloem.ingredient_id, self.bloem.pk)
        self.assertEqual(bloem.name, "TestBloem")
        self.assertEqual(bloem.percentage, Decimal("100"))
        self.assertTrue(bloem.is_flour)
        self.assertEqual(bloem.category, "bloem")
        self.assertEqual(bloem.allergens, ("gluten (tarwe)",))
        self.assertFalse(bloem.allergen_free)
        self.assertEqual(bloem.cost_per_kg, Decimal("0.80"))
        self.assertEqual(bloem.energy_kj, Decimal("1460"))
        self.assertEqual(bloem.protein, Decimal("10.0"))

    def test_allergen_free_ingredient(self) -> None:
        payload = build_payload_from_recipe(self.recipe, quantity=1, piece_weight=Decimal("1000"))
        water = payload.ingredients[1]
        self.assertEqual(water.allergens, ())
        self.assertTrue(water.allergen_free)
        self.assertIsNone(water.energy_kj)

    def test_payload_calculates(self) -> None:
        """Payload from DB calculates correctly via the new engine."""
        payload = build_payload_from_recipe(self.recipe, quantity=1, piece_weight=Decimal("1000"))
        results = calculate_components(payload)
        self.assertEqual(len(results), 1)
        total = sum(r.grams for r in results[0].ingredients)
        self.assertAlmostEqual(float(total), 1000, delta=1)


class BuildPayloadWithCompositionTests(MadeFlowTestCase):
    """Build payload from a recipe with child compositions."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="CompBloem", category="bloem"
        )
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="CompWater", category="vloeistof"
        )
        self.rogge = Ingredient.objects.create(
            tenant=self.tenant, name="CompRogge", category="bloem"
        )

        # Levain (child recipe)
        self.levain = Recipe.objects.create(
            tenant=self.tenant, name="CompLevain", prep_time_hours=16
        )
        RecipeIngredient.objects.create(
            recipe=self.levain,
            ingredient=self.rogge,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.levain,
            ingredient=self.water,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=1,
        )

        # Parent recipe
        self.recipe = Recipe.objects.create(tenant=self.tenant, name="Brood")
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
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
        RecipeComposition.objects.create(
            parent_recipe=self.recipe,
            child_recipe=self.levain,
            role="voorbereiding",
            percentage=Decimal("30"),
            display_order=0,
        )

    def test_component_in_payload(self) -> None:
        payload = build_payload_from_recipe(self.recipe, quantity=1, piece_weight=Decimal("1000"))
        self.assertEqual(len(payload.components), 1)
        comp = payload.components[0]
        self.assertEqual(comp.recipe_name, "CompLevain")
        self.assertEqual(comp.role, "voorbereiding")
        self.assertEqual(comp.percentage, Decimal("30"))
        self.assertEqual(comp.prep_time_hours, 16)
        self.assertEqual(len(comp.ingredients), 2)
        self.assertEqual(comp.ingredients[0].name, "CompRogge")

    def test_recursive_calculation(self) -> None:
        """Payload with composition calculates through new engine."""
        payload = build_payload_from_recipe(self.recipe, quantity=1, piece_weight=Decimal("1000"))
        results = calculate_components(payload)
        # 2 components: main recipe + levain
        self.assertEqual(len(results), 2)
        self.assertEqual(results[1].recipe_name, "CompLevain")
        self.assertEqual(results[1].role, "voorbereiding")

        total_main = sum(r.grams for r in results[0].ingredients)
        total_levain = sum(r.grams for r in results[1].ingredients)
        self.assertAlmostEqual(float(total_main + total_levain), 1000, delta=1)


class BuildPayloadBasisdeegTests(MadeFlowTestCase):
    """Build payload for a wrapper recipe with basisdeeg."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="BDBloem", category="bloem")
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="BDWater", category="vloeistof"
        )
        self.zaden = Ingredient.objects.create(
            tenant=self.tenant, name="BDZaden", category="overig"
        )

        # Basisdeeg recipe
        self.basis = Recipe.objects.create(tenant=self.tenant, name="Basisbrood")
        RecipeIngredient.objects.create(
            recipe=self.basis,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.basis,
            ingredient=self.water,
            percentage=Decimal("65"),
            is_flour=False,
            display_order=1,
        )

        # Soaker recipe
        self.soaker = Recipe.objects.create(tenant=self.tenant, name="Soaker")
        RecipeIngredient.objects.create(
            recipe=self.soaker,
            ingredient=self.zaden,
            amount_grams=Decimal("100"),
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.soaker,
            ingredient=self.water,
            amount_grams=Decimal("100"),
            display_order=1,
        )

        # Wrapper recipe
        self.wrapper = Recipe.objects.create(
            tenant=self.tenant, name="Zadenbrood", input_mode="gram"
        )
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper,
            child_recipe=self.soaker,
            role="voorbereiding",
            amount_grams=Decimal("200"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.wrapper,
            child_recipe=self.basis,
            role="basisdeeg",
            display_order=1,
        )

    def test_basisdeeg_in_payload(self) -> None:
        payload = build_payload_from_recipe(self.wrapper, quantity=1, piece_weight=Decimal("1000"))
        self.assertEqual(len(payload.ingredients), 0)
        self.assertEqual(len(payload.components), 2)

        soaker = payload.components[0]
        self.assertEqual(soaker.role, "voorbereiding")
        self.assertEqual(soaker.amount_grams, Decimal("200"))

        basis = payload.components[1]
        self.assertEqual(basis.role, "basisdeeg")
        self.assertIsNone(basis.amount_grams)

    def test_basisdeeg_rest_weight(self) -> None:
        """Basisdeeg gets target minus voorbereiding via new engine."""
        payload = build_payload_from_recipe(self.wrapper, quantity=1, piece_weight=Decimal("1000"))
        results = calculate_components(payload)
        # 3 nodes: wrapper(empty), soaker, basisdeeg
        self.assertEqual(len(results), 3)

        soaker_total = sum(r.grams for r in results[1].ingredients)
        basis_total = sum(r.grams for r in results[2].ingredients)
        self.assertAlmostEqual(float(soaker_total), 200, delta=1)
        self.assertAlmostEqual(float(basis_total), 800, delta=1)
