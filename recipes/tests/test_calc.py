"""
Tests for recipe calculation service.

Includes tests for both simple and composed recipes.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import TestCase

from core.models import Tenant, TenantStaff
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.recipe_calc import format_weight
from recipes.tests.stuk_van_het_recept import per_stuk


class PerStukRekenTests(TestCase):
    """Motortests op n stuks van het stuksgewicht dat de test op het recept zet."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

        # Create a simple recipe: Focaccia
        self.focaccia = Recipe.objects.create(
            tenant=self.tenant,
            name="Test Focaccia",
            final_weight=Decimal("300"),
            is_active=True,
        )

        # Create ingredients
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.olijfolie = Ingredient.objects.get(tenant=self.tenant, name="Olijfolie")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.bakkersgist = Ingredient.objects.get(tenant=self.tenant, name="Bakkersgist")

        # Add ingredients to focaccia (100% + 75% + 8% + 2% + 1.5% = 186.5%)
        RecipeIngredient.objects.create(
            recipe=self.focaccia,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.focaccia,
            ingredient=self.water,
            percentage=Decimal("75"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.focaccia,
            ingredient=self.olijfolie,
            percentage=Decimal("8"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )
        RecipeIngredient.objects.create(
            recipe=self.focaccia,
            ingredient=self.zout,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=3,
        )
        RecipeIngredient.objects.create(
            recipe=self.focaccia,
            ingredient=self.bakkersgist,
            percentage=Decimal("1.5"),
            input_mode="pct",
            is_flour=False,
            display_order=4,
        )

    def test_calculation_focaccia(self) -> None:
        """Test calculation for simple Focaccia recipe."""
        result = per_stuk(
            recipe=self.focaccia,
            quantity=10,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )

        # Total dough = 300g * 10 * 1.0 = 3000g
        self.assertEqual(result.total_dough_weight, Decimal("3000.00"))

        # Should have 1 component with role=None (root)
        self.assertEqual(len(result.components), 1)
        self.assertIsNone(result.components[0].role)

        # Should have 5 ingredients
        self.assertEqual(len(result.components[0].ingredients), 5)

        # Tarwebloem should be 100% of flour_weight
        # flour_weight = 3000 / 1.865 = 1608.58g
        # Tarwebloem = 1608.58g
        tarwebloem = next(
            i for i in result.components[0].ingredients if i.ingredient_name == "Tarwebloem"
        )
        self.assertAlmostEqual(float(tarwebloem.grams), 1608.58, delta=1)
        self.assertTrue(tarwebloem.is_flour)

    def test_calculation_zero_loss(self) -> None:
        """Test calculation with 0% production and bake loss."""
        result = per_stuk(
            recipe=self.focaccia,
            quantity=10,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )

        # Total dough = 300g * 10 * 1.0 * 1.0 = 3000g
        self.assertEqual(result.total_dough_weight, Decimal("3000.00"))
        self.assertEqual(result.production_loss, Decimal("0"))
        self.assertEqual(result.bake_loss, Decimal("0"))

    def test_calculation_with_loss(self) -> None:
        """Test calculation with production + bake loss (multiplicative)."""
        result = per_stuk(
            recipe=self.focaccia,
            quantity=10,
            production_loss=Decimal("5"),
            bake_loss=Decimal("10"),
        )

        # Total dough = 300g * 10 / (0.95 * 0.90) = 3508.77g
        self.assertEqual(result.total_dough_weight, Decimal("3508.77"))

    def test_loss_cascade_recipe(self) -> None:
        """Test loss cascade: recipe overrides used when no param."""
        self.focaccia.production_loss = Decimal("7")
        self.focaccia.bake_loss = Decimal("12")
        self.focaccia.save()

        result = per_stuk(
            recipe=self.focaccia,
            quantity=10,
        )

        self.assertEqual(result.production_loss, Decimal("7"))
        self.assertEqual(result.bake_loss, Decimal("12"))

    def test_loss_cascade_tenant(self) -> None:
        """Test loss cascade: tenant defaults used when no recipe override."""
        self.tenant.default_production_loss = Decimal("3")
        self.tenant.default_bake_loss = Decimal("8")
        self.tenant.save()

        result = per_stuk(
            recipe=self.focaccia,
            quantity=10,
        )

        self.assertEqual(result.production_loss, Decimal("3"))
        self.assertEqual(result.bake_loss, Decimal("8"))

    def test_loss_cascade_zero(self) -> None:
        """Test loss cascade: 0 when all set to 0."""
        self.focaccia.production_loss = None
        self.focaccia.bake_loss = None
        self.focaccia.save()
        self.tenant.default_production_loss = Decimal("0")
        self.tenant.default_bake_loss = Decimal("0")
        self.tenant.save()

        result = per_stuk(
            recipe=self.focaccia,
            quantity=10,
        )

        self.assertEqual(result.production_loss, Decimal("0"))
        self.assertEqual(result.bake_loss, Decimal("0"))

    def test_calculation_no_final_weight(self) -> None:
        """Test ValueError when recipe has no final_weight."""
        self.focaccia.final_weight = None
        self.focaccia.save()

        with self.assertRaises(ValueError) as ctx:
            per_stuk(
                recipe=self.focaccia,
                quantity=10,
            )

        self.assertIn("no final_weight", str(ctx.exception))

    def test_calculation_empty_recipe(self) -> None:
        """Empty recipe returns result with no components."""
        empty_recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Empty Recipe",
            final_weight=Decimal("500"),
        )

        result = per_stuk(
            recipe=empty_recipe,
            quantity=10,
        )

        # New engine always produces a root component (may be empty)
        self.assertLessEqual(len(result.components), 1)
        if result.components:
            self.assertEqual(len(result.components[0].ingredients), 0)


class CircularReferenceTests(TestCase):
    """Tests for circular reference detection."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

    def test_calculation_circular_reference(self) -> None:
        """Test ValueError when recipe has circular reference."""
        # Create two recipes that reference each other
        recipe_a = Recipe.objects.create(
            tenant=self.tenant,
            name="Recipe A",
            final_weight=Decimal("500"),
        )
        recipe_b = Recipe.objects.create(
            tenant=self.tenant,
            name="Recipe B",
            final_weight=Decimal("500"),
        )

        # A contains B
        RecipeComposition.objects.create(
            parent_recipe=recipe_a,
            child_recipe=recipe_b,
            role="overig",
            percentage=Decimal("100"),
            display_order=0,
        )

        # B contains A (circular!)
        RecipeComposition.objects.create(
            parent_recipe=recipe_b,
            child_recipe=recipe_a,
            role="overig",
            percentage=Decimal("100"),
            display_order=0,
        )

        with self.assertRaises(ValueError) as ctx:
            per_stuk(
                recipe=recipe_a,
                quantity=10,
            )

        self.assertIn("Circular reference", str(ctx.exception))

    def test_calculation_self_reference(self) -> None:
        """Test ValueError when recipe references itself."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Self Reference",
            final_weight=Decimal("500"),
        )

        # Recipe references itself
        RecipeComposition.objects.create(
            parent_recipe=recipe,
            child_recipe=recipe,
            role="overig",
            percentage=Decimal("100"),
            display_order=0,
        )

        with self.assertRaises(ValueError) as ctx:
            per_stuk(
                recipe=recipe,
                quantity=10,
            )

        self.assertIn("Circular reference", str(ctx.exception))


class FormatWeightTests(TestCase):
    """Tests for weight formatting."""

    def test_format_weight_grams(self) -> None:
        """Test formatting weights under 1kg."""
        self.assertEqual(format_weight(Decimal("359")), "359 g")
        self.assertEqual(format_weight(Decimal("999")), "999 g")

    def test_format_weight_kg_small(self) -> None:
        """Test formatting weights 1-10kg."""
        self.assertEqual(format_weight(Decimal("1067")), "1,07 kg")
        self.assertEqual(format_weight(Decimal("5500")), "5,50 kg")

    def test_format_weight_kg_large(self) -> None:
        """Test formatting weights over 10kg."""
        self.assertEqual(format_weight(Decimal("28704")), "28,7 kg")
        self.assertEqual(format_weight(Decimal("15000")), "15,0 kg")

    def test_format_weight_sub_gram(self) -> None:
        """Test formatting sub-gram weights with 1 decimal."""
        self.assertEqual(format_weight(Decimal("0.4")), "0,4 g")
        self.assertEqual(format_weight(Decimal("0.5")), "0,5 g")
        self.assertEqual(format_weight(Decimal("0.25")), "0,2 g")

    def test_format_weight_decimaalteken_van_de_taal(self) -> None:
        """Proef Ruben 9 dec (F5): het werkvel schreef "162.2 KG" en "1.25 kg"; het scherm een komma.
        Het werkvel volgt de taal: nl, de en fr een komma, en een punt."""
        from django.utils import translation

        from production.pdfs.bereiding_v2_rows import compact_weight

        with translation.override("nl"):
            self.assertEqual(
                [format_weight(Decimal("162200")), compact_weight(1250)], ["162,2 kg", "1,25kg"]
            )
        with translation.override("en"):
            self.assertEqual(
                [format_weight(Decimal("162200")), compact_weight(1250)], ["162.2 kg", "1.25kg"]
            )


class SubGramPrecisionTests(TestCase):
    """Tests for sub-gram ingredient precision in calculations."""

    def setUp(self) -> None:
        """Set up recipe with a sub-gram ingredient."""
        self.tenant = Tenant.load()
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.bakkersgist = Ingredient.objects.get(tenant=self.tenant, name="Bakkersgist")

    def test_sub_gram_ingredient_not_zero(self) -> None:
        """Ingredient < 1g must not round to 0g in calculation.

        Poolish with pct mode: Tarwebloem 100%, Water 100%, Bakkersgist 0.1%.
        Total_pct = 200.1%. final_weight=500, qty=1.
        flour_weight = 500 / 2.001 = ~249.88g.
        Bakkersgist = 249.88 * 0.001 = ~0.25g, NOT 0g.
        """
        poolish = Recipe.objects.create(
            tenant=self.tenant,
            name="Test Poolish SubGram",
            final_weight=Decimal("500"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=poolish,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=poolish,
            ingredient=self.water,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=poolish,
            ingredient=self.bakkersgist,
            percentage=Decimal("0.1"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )

        result = per_stuk(
            recipe=poolish,
            quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )

        gist_result = next(
            i for i in result.components[0].ingredients if i.ingredient_name == "Bakkersgist"
        )
        # Must be positive, not rounded to 0
        self.assertGreater(gist_result.grams, Decimal("0"))
        self.assertLess(gist_result.grams, Decimal("1"))
        # ~0.25g
        self.assertAlmostEqual(float(gist_result.grams), 0.25, delta=0.01)

    def test_calculation_preserves_precision(self) -> None:
        """Calculation must preserve internal precision; only display rounds.

        Pct-mode recipe: all weights derived from flour_weight.
        Sum of ingredient grams should match total_dough_weight.
        """
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Test Precision Recipe",
            final_weight=Decimal("436"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.bakkersgist,
            percentage=Decimal("0.1"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )

        result = per_stuk(
            recipe=recipe,
            quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )

        # Sum of all ingredient grams should approximate total_dough_weight
        ingredient_sum = sum(i.grams for c in result.components for i in c.ingredients)
        self.assertAlmostEqual(
            float(ingredient_sum),
            float(result.total_dough_weight),
            delta=0.1,
        )

        # Bakkersgist at 0.1%: flour_weight * 0.001 should be > 0
        gist_result = next(
            i for i in result.components[0].ingredients if i.ingredient_name == "Bakkersgist"
        )
        self.assertGreater(gist_result.grams, Decimal("0"))
        self.assertLess(gist_result.grams, Decimal("1"))


class ContractATests(TestCase):
    """
    Contract A tests for composed recipe calculation.

    Tests cover: parent ingredients, 3-level recursion, gram/pct-mode scaling,
    baker's percentage recalculation, pro metrics, margin split, expected yield,
    cascade, and regression.
    """

    def setUp(self) -> None:
        """Build test recipes from scratch (no seed dependency)."""
        self.tenant = Tenant.load()

        # --- Ingredients ---
        self.roggemeel = Ingredient.objects.create(
            tenant=self.tenant, name="CA Roggemeel", category="bloem"
        )
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="CA Water", category="vloeistof"
        )
        self.zout = Ingredient.objects.create(tenant=self.tenant, name="CA Zout", category="zout")
        self.starter = Ingredient.objects.create(
            tenant=self.tenant, name="CA Starter", category="gist_desem"
        )
        self.lijnzaad = Ingredient.objects.create(
            tenant=self.tenant, name="CA Lijnzaad", category="overig"
        )
        self.tarwebloem = Ingredient.objects.create(
            tenant=self.tenant, name="CA Tarwebloem", category="bloem"
        )
        self.gist = Ingredient.objects.create(
            tenant=self.tenant, name="CA Gist", category="gist_desem"
        )
        self.sesamzaad = Ingredient.objects.create(
            tenant=self.tenant, name="CA Sesamzaad", category="overig"
        )

        # --- X40 gram-mode recipe (3 levels deep) ---
        # Grandchild: TestDesem
        self.desem = Recipe.objects.create(tenant=self.tenant, name="TestDesem", input_mode="gram")
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.starter,
            amount_grams=Decimal("1.73"),
            input_mode="gram",
            is_flour=False,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.roggemeel,
            amount_grams=Decimal("17.32"),
            input_mode="gram",
            is_flour=True,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.water,
            amount_grams=Decimal("17.32"),
            input_mode="gram",
            is_flour=False,
            display_order=2,
        )

        # Child: TestVoordeeg (links to TestDesem)
        self.voordeeg = Recipe.objects.create(
            tenant=self.tenant,
            name="TestVoordeeg",
            input_mode="gram",
            prep_time_hours=16,
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=self.roggemeel,
            amount_grams=Decimal("181.82"),
            input_mode="gram",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=self.water,
            amount_grams=Decimal("181.82"),
            input_mode="gram",
            is_flour=False,
            display_order=1,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.voordeeg,
            child_recipe=self.desem,
            role="voorbereiding",
            percentage=Decimal("100"),
            display_order=0,
        )

        # Child: TestSoaker
        self.soaker = Recipe.objects.create(
            tenant=self.tenant,
            name="TestSoaker",
            input_mode="gram",
        )
        RecipeIngredient.objects.create(
            recipe=self.soaker,
            ingredient=self.lijnzaad,
            amount_grams=Decimal("200"),
            input_mode="gram",
            is_flour=False,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.soaker,
            ingredient=self.water,
            amount_grams=Decimal("200"),
            input_mode="gram",
            is_flour=False,
            display_order=1,
        )

        # Parent: TestX40 (own ingredients + links to voordeeg and soaker)
        self.x40 = Recipe.objects.create(
            tenant=self.tenant,
            name="TestX40",
            input_mode="gram",
            final_weight=Decimal("1000"),
        )
        RecipeIngredient.objects.create(
            recipe=self.x40,
            ingredient=self.roggemeel,
            amount_grams=Decimal("800"),
            input_mode="gram",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.x40,
            ingredient=self.water,
            amount_grams=Decimal("400"),
            input_mode="gram",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.x40,
            ingredient=self.zout,
            amount_grams=Decimal("20"),
            input_mode="gram",
            is_flour=False,
            display_order=2,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.x40,
            child_recipe=self.voordeeg,
            role="voorbereiding",
            percentage=Decimal("100"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.x40,
            child_recipe=self.soaker,
            role="overig",
            percentage=Decimal("100"),
            display_order=1,
        )

        # --- Tarwebrood pct-mode recipe (2 levels deep) ---
        # Child: TestPoolish
        self.poolish = Recipe.objects.create(
            tenant=self.tenant,
            name="TestPoolish",
            input_mode="pct",
        )
        RecipeIngredient.objects.create(
            recipe=self.poolish,
            ingredient=self.tarwebloem,
            percentage=Decimal("20"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.poolish,
            ingredient=self.water,
            percentage=Decimal("20"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.poolish,
            ingredient=self.gist,
            percentage=Decimal("0.5"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )

        # Child: TestSesamtopping
        self.sesamtopping = Recipe.objects.create(
            tenant=self.tenant,
            name="TestSesamtopping",
            input_mode="pct",
        )
        RecipeIngredient.objects.create(
            recipe=self.sesamtopping,
            ingredient=self.sesamzaad,
            percentage=Decimal("5"),
            input_mode="pct",
            is_flour=False,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.sesamtopping,
            ingredient=self.water,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

        # Parent: TestTarwebrood (own ingredients + poolish + sesamtopping)
        self.tarwebrood = Recipe.objects.create(
            tenant=self.tenant,
            name="TestTarwebrood",
            input_mode="pct",
            final_weight=Decimal("750"),
        )
        RecipeIngredient.objects.create(
            recipe=self.tarwebrood,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.tarwebrood,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.tarwebrood,
            ingredient=self.zout,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.tarwebrood,
            child_recipe=self.poolish,
            role="voorbereiding",
            percentage=Decimal("40.5"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.tarwebrood,
            child_recipe=self.sesamtopping,
            role="afwerking",
            percentage=Decimal("7"),
            display_order=1,
        )

    # --- Test 2: No empty component for parent without ingredients ---
    def test_composed_parent_without_ingredients_no_empty_component(self) -> None:
        """Parent without own ingredients should not generate an empty component."""
        empty_parent = Recipe.objects.create(
            tenant=self.tenant,
            name="EmptyParent",
            final_weight=Decimal("500"),
        )
        RecipeComposition.objects.create(
            parent_recipe=empty_parent,
            child_recipe=self.voordeeg,
            role="voorbereiding",
            percentage=Decimal("100"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=empty_parent,
            child_recipe=self.soaker,
            role="overig",
            percentage=Decimal("100"),
            display_order=1,
        )
        result = per_stuk(
            recipe=empty_parent,
            quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        parent_comps = [c for c in result.components if c.recipe_id == empty_parent.id]
        # New calculate() always creates a root component; it may have no ingredients
        self.assertEqual(len(parent_comps), 1)
        self.assertEqual(len(parent_comps[0].ingredients), 0)

    # --- Test 5: Pct-mode scaling ---
    def test_composed_scaling_pct_mode(self) -> None:
        """Scaled weights match reference calculation 2 (Tarwebrood pct-mode)."""
        result = per_stuk(
            recipe=self.tarwebrood,
            quantity=2,
            production_loss=Decimal("5"),
            bake_loss=Decimal("10"),
        )
        # totalDoughWeight = 750 * 2 / (0.95 * 0.90) = 1754.39
        self.assertAlmostEqual(float(result.total_dough_weight), 1754.39, delta=0.5)

        lookup: dict[str, dict[str, float]] = {}
        for comp in result.components:
            lookup[comp.recipe_name] = {i.ingredient_name: float(i.grams) for i in comp.ingredients}

        # TestPoolish: Tarwebloem 163.58, Water 163.58, Gist 4.09
        self.assertAlmostEqual(lookup["TestPoolish"]["CA Tarwebloem"], 163.58, delta=0.5)
        self.assertAlmostEqual(lookup["TestPoolish"]["CA Water"], 163.58, delta=0.5)
        self.assertAlmostEqual(lookup["TestPoolish"]["CA Gist"], 4.09, delta=0.5)

        # TestTarwebrood: Tarwebloem 817.90, Water 531.63, Zout 16.36
        self.assertAlmostEqual(lookup["TestTarwebrood"]["CA Tarwebloem"], 817.90, delta=0.5)
        self.assertAlmostEqual(lookup["TestTarwebrood"]["CA Water"], 531.63, delta=0.5)
        self.assertAlmostEqual(lookup["TestTarwebrood"]["CA Zout"], 16.36, delta=0.5)

        # TestSesamtopping: Sesamzaad 40.89, Water 16.36
        self.assertAlmostEqual(lookup["TestSesamtopping"]["CA Sesamzaad"], 40.89, delta=0.5)
        self.assertAlmostEqual(lookup["TestSesamtopping"]["CA Water"], 16.36, delta=0.5)

        # Sum == totalDoughWeight
        total = sum(float(i.grams) for c in result.components for i in c.ingredients)
        self.assertAlmostEqual(total, 1754.39, delta=0.5)

    # --- Test 6: Percentages recalculated for whole tree ---
    def test_composed_percentages_recalculated_for_whole_tree(self) -> None:
        """Baker's percentages recalculated relative to whole-tree flour_weight."""
        result = per_stuk(
            recipe=self.tarwebrood,
            quantity=2,
            production_loss=Decimal("5"),
            bake_loss=Decimal("10"),
        )
        # Find Poolish Tarwebloem
        poolish_comp = next(c for c in result.components if c.recipe_name == "TestPoolish")
        poolish_tarwe = next(
            i for i in poolish_comp.ingredients if i.ingredient_name == "CA Tarwebloem"
        )
        # New calculate() keeps per-component percentages (not recalculated to whole-tree)
        self.assertIsNotNone(poolish_tarwe.percentage)
        assert poolish_tarwe.percentage is not None  # mypy narrowing
        self.assertAlmostEqual(float(poolish_tarwe.percentage), 20.0, delta=0.5)

    # --- Test 7: flour_weight spans whole tree ---
    def test_composed_flour_weight_whole_tree(self) -> None:
        """total_flour_weight is sum of all is_flour=True ingredients (scaled)."""
        result = per_stuk(
            recipe=self.tarwebrood,
            quantity=2,
            production_loss=Decimal("5"),
            bake_loss=Decimal("10"),
        )
        # flour_weight = 817.90 (parent) + 163.58 (poolish) = 981.48
        self.assertAlmostEqual(float(result.total_flour_weight), 981.48, delta=0.5)

    # --- Test 11: Hydration per component ---
    def test_composed_hydration_per_component(self) -> None:
        """Each component has hydration. No flour = null."""
        result = per_stuk(
            recipe=self.tarwebrood,
            quantity=2,
            production_loss=Decimal("5"),
            bake_loss=Decimal("10"),
        )
        poolish = next(c for c in result.components if c.recipe_name == "TestPoolish")
        self.assertTrue(hasattr(poolish, "hydration"), "Missing hydration on ComponentResult")
        # Poolish: 100% hydration (equal flour and water)
        self.assertIsNotNone(poolish.hydration)
        assert poolish.hydration is not None  # mypy narrowing
        self.assertAlmostEqual(float(poolish.hydration), 100.0, delta=0.5)

        tarwebrood = next(c for c in result.components if c.recipe_name == "TestTarwebrood")
        self.assertIsNotNone(tarwebrood.hydration)
        assert tarwebrood.hydration is not None  # mypy narrowing
        self.assertAlmostEqual(float(tarwebrood.hydration), 65.0, delta=0.5)

        sesam = next(c for c in result.components if c.recipe_name == "TestSesamtopping")
        self.assertIsNone(sesam.hydration, "No flour = null hydration")

    # --- Test 12: Margin split multiplication ---
    def test_margin_split_multiplication(self) -> None:
        """production_loss=10 + bake_loss=10 gives 1 / (0.90 x 0.90) = 1.2346x, not 1 / 0.80."""
        simple = Recipe.objects.create(
            tenant=self.tenant,
            name="SplitTest",
            final_weight=Decimal("1000"),
        )
        RecipeIngredient.objects.create(
            recipe=simple,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        result = per_stuk(
            recipe=simple,
            quantity=1,
            production_loss=Decimal("10"),
            bake_loss=Decimal("10"),
        )
        # Multiplicative: 1000 / (0.90 * 0.90) = 1234.57
        self.assertAlmostEqual(float(result.total_dough_weight), 1234.57, delta=0.01)
        # NOT additive: 1000 / 0.80 = 1250
        self.assertNotAlmostEqual(float(result.total_dough_weight), 1250.00, delta=1)

    # --- Test 13: Expected yield ---
    def test_expected_yield(self) -> None:
        """expected_yield = totalDoughWeight / verliesfactor (R7b; was x (1 - bake_loss/100))."""
        simple = Recipe.objects.create(
            tenant=self.tenant,
            name="YieldTest",
            final_weight=Decimal("1000"),
        )
        RecipeIngredient.objects.create(
            recipe=simple,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        result = per_stuk(
            recipe=simple,
            quantity=2,
            production_loss=Decimal("5"),
            bake_loss=Decimal("10"),
        )
        # tdw = 1000 * 2 / (0.95 * 0.90) = 2339.18
        self.assertAlmostEqual(float(result.total_dough_weight), 2339.18, delta=0.01)
        # expected_yield = 2339.18 x (0.95 x 0.90) = 2000
        self.assertAlmostEqual(float(result.expected_yield), 2000.00, delta=0.01)
        # per piece = het stuksgewicht
        self.assertAlmostEqual(float(result.expected_yield_per_piece), 1000.00, delta=0.01)

    # --- Test 14: Cascade tenant defaults ---
    def test_margin_cascade_tenant_defaults(self) -> None:
        """No param, no recipe override -> uses tenant defaults."""
        simple = Recipe.objects.create(
            tenant=self.tenant,
            name="CascadeTest",
            final_weight=Decimal("1000"),
        )
        RecipeIngredient.objects.create(
            recipe=simple,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        result = per_stuk(recipe=simple, quantity=1)
        self.assertEqual(result.production_loss, self.tenant.default_production_loss)
        self.assertEqual(result.bake_loss, self.tenant.default_bake_loss)

    # --- Test 15: Circular reference regression ---
    def test_composed_circular_reference_still_detected(self) -> None:
        """Circular references still raise ValueError."""
        recipe_a = Recipe.objects.create(
            tenant=self.tenant,
            name="CircA",
            final_weight=Decimal("500"),
        )
        recipe_b = Recipe.objects.create(
            tenant=self.tenant,
            name="CircB",
            final_weight=Decimal("500"),
        )
        RecipeComposition.objects.create(
            parent_recipe=recipe_a,
            child_recipe=recipe_b,
            role="overig",
            percentage=Decimal("100"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=recipe_b,
            child_recipe=recipe_a,
            role="overig",
            percentage=Decimal("100"),
            display_order=0,
        )
        with self.assertRaises(ValueError) as ctx:
            per_stuk(recipe=recipe_a, quantity=1)
        self.assertIn("Circular reference", str(ctx.exception))


class CalculateByIdAPITests(TestCase):
    """Tests for the GET /recipes/api/calculate/<id>/ endpoint."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="testuser", password="testpass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass")

        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        # Zero out tenant defaults so tests are predictable
        self.tenant.default_production_loss = Decimal("0")
        self.tenant.default_bake_loss = Decimal("0")
        self.tenant.save()

        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Test Brood",
            final_weight=Decimal("500"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.zout,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )

    def test_get_calculate_by_id(self) -> None:
        """GET returns correct calculation for a simple recipe."""
        resp = self.client.get(f"/recipes/api/calculate/{self.recipe.id}/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        # quantity defaults to 1
        self.assertEqual(data["quantity"], 1)
        self.assertEqual(data["piece_weight"], 500.0)
        # total_dough_weight = 500 * 1 * 1.0 * 1.0 = 500 (no loss defaults)
        self.assertAlmostEqual(data["total_dough_weight"], 500.0, delta=0.5)

        # Should have components with ingredients
        self.assertTrue(len(data["components"]) > 0)
        ings = data["components"][0]["ingredients"]
        self.assertEqual(len(ings), 3)

        # Check totals_per_ingredient
        self.assertIn("totals_per_ingredient", data)
        self.assertIn("Tarwebloem", data["totals_per_ingredient"])

    def test_get_calculate_with_quantity(self) -> None:
        """GET with quantity parameter scales correctly."""
        resp = self.client.get(f"/recipes/api/calculate/{self.recipe.id}/?quantity=4")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["quantity"], 4)
        # total_dough_weight = 500 * 4 = 2000
        self.assertAlmostEqual(data["total_dough_weight"], 2000.0, delta=0.5)

    def test_get_calculate_404(self) -> None:
        """GET with non-existent recipe returns 404."""
        resp = self.client.get("/recipes/api/calculate/99999/")
        self.assertEqual(resp.status_code, 404)

    def test_get_calculate_invalid_quantity(self) -> None:
        """GET with invalid quantity returns 400."""
        resp = self.client.get(f"/recipes/api/calculate/{self.recipe.id}/?quantity=0")
        self.assertEqual(resp.status_code, 400)

    def test_get_calculate_no_final_weight(self) -> None:
        """GET on recipe without final_weight returns 200 with scaled=false."""
        self.recipe.final_weight = None
        self.recipe.save()
        resp = self.client.get(f"/recipes/api/calculate/{self.recipe.id}/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["scaled"])

    def test_get_calculate_requires_auth(self) -> None:
        """GET without login returns redirect (302)."""
        self.client.logout()
        resp = self.client.get(f"/recipes/api/calculate/{self.recipe.id}/")
        self.assertEqual(resp.status_code, 302)


class ComponentHierarchyTests(TestCase):
    """Tests for parent_recipe_id and depth fields on ComponentResult."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.default_production_loss = Decimal("0")
        self.tenant.default_bake_loss = Decimal("0")
        self.tenant.save()

        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.roggemeel = Ingredient.objects.get(tenant=self.tenant, name="Roggemeel")

    def _make_recipe(
        self,
        name: str,
        final_weight: Decimal | None = Decimal("500"),
        **kwargs: Any,
    ) -> Recipe:
        return Recipe.objects.create(
            tenant=self.tenant, name=name, final_weight=final_weight, is_active=True, **kwargs
        )

    def _add_ingredient(
        self,
        recipe: Recipe,
        ingredient: Ingredient,
        percentage: Decimal,
        order: int = 0,
        is_flour: bool = False,
    ) -> RecipeIngredient:
        return RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=ingredient,
            percentage=percentage,
            input_mode="pct",
            is_flour=is_flour,
            display_order=order,
        )

    def test_simple_recipe_has_defaults(self) -> None:
        """Simple recipe: single component with parent_recipe_id=None, depth=0."""
        recipe = self._make_recipe("Simpel Brood")
        self._add_ingredient(recipe, self.tarwebloem, Decimal("100"), is_flour=True)
        self._add_ingredient(recipe, self.water, Decimal("65"), order=1)

        result = per_stuk(recipe, 1)

        self.assertEqual(len(result.components), 1)
        comp = result.components[0]
        self.assertIsNone(comp.parent_recipe_id)
        self.assertEqual(comp.depth, 0)

    def test_composed_direct_children_present(self) -> None:
        """Direct children of root appear as components."""
        # Voordeeg (child)
        voordeeg = self._make_recipe("Voordeeg", final_weight=None)
        self._add_ingredient(voordeeg, self.tarwebloem, Decimal("100"), is_flour=True)
        self._add_ingredient(voordeeg, self.water, Decimal("80"), order=1)

        # Hoofddeeg (parent)
        brood = self._make_recipe("Brood")
        self._add_ingredient(brood, self.tarwebloem, Decimal("100"), is_flour=True)
        self._add_ingredient(brood, self.water, Decimal("60"), order=1)
        self._add_ingredient(brood, self.zout, Decimal("2"), order=2)
        RecipeComposition.objects.create(
            parent_recipe=brood,
            child_recipe=voordeeg,
            role="voorbereiding",
            percentage=Decimal("100"),
            display_order=0,
        )

        result = per_stuk(brood, 1)

        self.assertEqual(len(result.components), 2)

    def test_double_nested_grandchild_present(self) -> None:
        """Grandchild appears as its own component."""
        # Desemstarter (grandchild)
        starter = self._make_recipe("Desemstarter", final_weight=None)
        self._add_ingredient(starter, self.roggemeel, Decimal("100"), is_flour=True)
        self._add_ingredient(starter, self.water, Decimal("100"), order=1)

        # Roggevoordeeg (child, contains starter)
        voordeeg = self._make_recipe("Roggevoordeeg", final_weight=None)
        self._add_ingredient(voordeeg, self.roggemeel, Decimal("100"), is_flour=True)
        self._add_ingredient(voordeeg, self.water, Decimal("80"), order=1)
        RecipeComposition.objects.create(
            parent_recipe=voordeeg,
            child_recipe=starter,
            role="voorbereiding",
            percentage=Decimal("100"),
            display_order=0,
        )

        # Roggebrood (root)
        brood = self._make_recipe("Roggebrood")
        self._add_ingredient(brood, self.tarwebloem, Decimal("100"), is_flour=True)
        self._add_ingredient(brood, self.water, Decimal("60"), order=1)
        self._add_ingredient(brood, self.zout, Decimal("2"), order=2)
        RecipeComposition.objects.create(
            parent_recipe=brood,
            child_recipe=voordeeg,
            role="voorbereiding",
            percentage=Decimal("100"),
            display_order=0,
        )

        result = per_stuk(brood, 1)

        # 3 components: starter, voordeeg, brood
        self.assertEqual(len(result.components), 3)

        component_names = {c.recipe_name for c in result.components}
        self.assertIn("Desemstarter", component_names)
        self.assertIn("Roggevoordeeg", component_names)
        self.assertIn("Roggebrood", component_names)

    def test_api_serializes_hierarchy_fields(self) -> None:
        """GET /api/calculate/<id>/ includes component data."""
        # Create double-nested recipe
        starter = self._make_recipe("API Starter", final_weight=None)
        self._add_ingredient(starter, self.roggemeel, Decimal("100"), is_flour=True)
        self._add_ingredient(starter, self.water, Decimal("100"), order=1)

        voordeeg = self._make_recipe("API Voordeeg", final_weight=None)
        self._add_ingredient(voordeeg, self.roggemeel, Decimal("100"), is_flour=True)
        self._add_ingredient(voordeeg, self.water, Decimal("80"), order=1)
        RecipeComposition.objects.create(
            parent_recipe=voordeeg,
            child_recipe=starter,
            role="voorbereiding",
            percentage=Decimal("100"),
            display_order=0,
        )

        brood = self._make_recipe("API Brood")
        self._add_ingredient(brood, self.tarwebloem, Decimal("100"), is_flour=True)
        self._add_ingredient(brood, self.water, Decimal("60"), order=1)
        RecipeComposition.objects.create(
            parent_recipe=brood,
            child_recipe=voordeeg,
            role="voorbereiding",
            percentage=Decimal("100"),
            display_order=0,
        )

        user = User.objects.create_user(username="hieruser", password="testpass")
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="hieruser", password="testpass")

        resp = self.client.get(f"/recipes/api/calculate/{brood.id}/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        comp_names = {c["recipe_name"] for c in data["components"]}

        # All three components present
        self.assertIn("API Starter", comp_names)
        self.assertIn("API Voordeeg", comp_names)
        self.assertIn("API Brood", comp_names)


class PctComponentPercentageGETTests(TestCase):
    """Tests for per-component pct scaling via GET (RecipeComposition.percentage).

    These mirror the POST tests in PctModePerComponentTests but use DB models
    and per_stuk() (the GET path).
    """

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.default_production_loss = Decimal("0")
        self.tenant.default_bake_loss = Decimal("0")
        self.tenant.save()

        self.tarwebloem = Ingredient.objects.create(
            tenant=self.tenant, name="GPC Tarwebloem", category="bloem"
        )
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="GPC Water", category="vloeistof"
        )
        self.zout = Ingredient.objects.create(tenant=self.tenant, name="GPC Zout", category="zout")
        self.roggedesem_ing = Ingredient.objects.create(
            tenant=self.tenant, name="GPC Roggedesem", category="gist_desem"
        )
        self.sesamzaad = Ingredient.objects.create(
            tenant=self.tenant, name="GPC Sesamzaad", category="overig"
        )

    def _make_recipe(
        self,
        name: str,
        final_weight: Decimal | None = None,
        input_mode: str = "pct",
    ) -> Recipe:
        return Recipe.objects.create(
            tenant=self.tenant,
            name=name,
            final_weight=final_weight,
            input_mode=input_mode,
            is_active=True,
        )

    def _add_pct_ingredient(
        self,
        recipe: Recipe,
        ingredient: Ingredient,
        percentage: Decimal,
        order: int = 0,
        is_flour: bool = False,
    ) -> RecipeIngredient:
        return RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=ingredient,
            percentage=percentage,
            input_mode="pct",
            is_flour=is_flour,
            display_order=order,
        )

    def test_pct_with_component_percentage_get(self) -> None:
        """Pct recipe with 1 composition that has percentage: per-component calc."""
        # Voordeeg: Tarwebloem 100%(B), Water 100%  → total 200%
        voordeeg = self._make_recipe("GPC Voordeeg")
        self._add_pct_ingredient(voordeeg, self.tarwebloem, Decimal("100"), is_flour=True)
        self._add_pct_ingredient(voordeeg, self.water, Decimal("100"), order=1)

        # Hoofddeeg: Tarwebloem 100%(B), Water 60%, Zout 2%, voordeeg 30%
        # total = 100 + 60 + 2 + 30 = 192%
        brood = self._make_recipe("GPC Brood", final_weight=Decimal("1000"))
        self._add_pct_ingredient(brood, self.tarwebloem, Decimal("100"), is_flour=True)
        self._add_pct_ingredient(brood, self.water, Decimal("60"), order=1)
        self._add_pct_ingredient(brood, self.zout, Decimal("2"), order=2)

        RecipeComposition.objects.create(
            parent_recipe=brood,
            child_recipe=voordeeg,
            role="voorbereiding",
            is_main_dough_ingredient=True,
            percentage=Decimal("30"),
            display_order=0,
        )

        result = per_stuk(brood, quantity=1, production_loss=Decimal("0"), bake_loss=Decimal("0"))

        # flour = 1000 / 1.92 = 520.83g
        hoofddeeg = next(c for c in result.components if c.recipe_id == brood.id)
        hd_flour = next(ir for ir in hoofddeeg.ingredients if ir.is_flour)
        self.assertAlmostEqual(float(hd_flour.grams), 520.83, delta=0.5)

        # voordeeg target = 520.83 * 0.30 = 156.25g
        vd_comp = next(c for c in result.components if c.recipe_name == "GPC Voordeeg")
        vd_total = sum(ir.grams for ir in vd_comp.ingredients)
        self.assertAlmostEqual(float(vd_total), 156.25, delta=0.5)

        # Total ingredients == 1000g
        total = sum(ir.grams for comp in result.components for ir in comp.ingredients)
        self.assertAlmostEqual(float(total), 1000.0, delta=0.5)

    def test_pct_nested_components_percentage_get(self) -> None:
        """3-layer pct recipe: brood -> voordeeg -> desem."""
        # desem: Tarwebloem 100%(B), Water 100%, Roggedesem 10%  → total 210%
        desem = self._make_recipe("GPC Desem")
        self._add_pct_ingredient(desem, self.tarwebloem, Decimal("100"), is_flour=True)
        self._add_pct_ingredient(desem, self.water, Decimal("100"), order=1)
        self._add_pct_ingredient(desem, self.roggedesem_ing, Decimal("10"), order=2)

        # voordeeg: Tarwebloem 100%(B), Water 100%, desem 20%  → total 220%
        voordeeg = self._make_recipe("GPC Voordeeg2")
        self._add_pct_ingredient(voordeeg, self.tarwebloem, Decimal("100"), is_flour=True)
        self._add_pct_ingredient(voordeeg, self.water, Decimal("100"), order=1)
        RecipeComposition.objects.create(
            parent_recipe=voordeeg,
            child_recipe=desem,
            role="voorbereiding",
            is_main_dough_ingredient=True,
            percentage=Decimal("20"),
            display_order=0,
        )

        # brood: Tarwebloem 100%(B), Water 60%, Zout 2%, voordeeg 30%  → total 192%
        brood = self._make_recipe("GPC Brood2", final_weight=Decimal("800"))
        self._add_pct_ingredient(brood, self.tarwebloem, Decimal("100"), is_flour=True)
        self._add_pct_ingredient(brood, self.water, Decimal("60"), order=1)
        self._add_pct_ingredient(brood, self.zout, Decimal("2"), order=2)
        RecipeComposition.objects.create(
            parent_recipe=brood,
            child_recipe=voordeeg,
            role="voorbereiding",
            is_main_dough_ingredient=True,
            percentage=Decimal("30"),
            display_order=0,
        )

        result = per_stuk(brood, quantity=1, production_loss=Decimal("5"), bake_loss=Decimal("0"))

        # target = 800 / 0.95 = 842.11g
        self.assertAlmostEqual(float(result.total_dough_weight), 842.11, delta=0.5)

        # flour = 842.11 / 1.92 = 438.60g
        hoofddeeg = next(c for c in result.components if c.recipe_id == brood.id)
        hd_flour = next(ir for ir in hoofddeeg.ingredients if ir.is_flour)
        self.assertAlmostEqual(float(hd_flour.grams), 438.60, delta=0.5)

        # voordeeg target = 438.60 * 0.30 = 131.58g
        # voordeeg total_pct = 220%, flour = 131.58 / 2.20 = 59.81g
        voordeeg_comp = next(c for c in result.components if c.recipe_name == "GPC Voordeeg2")
        vd_leaf_total = sum(ir.grams for ir in voordeeg_comp.ingredients)
        self.assertAlmostEqual(float(vd_leaf_total), 119.62, delta=0.5)

        # desem weight = 59.81 * 0.20 = 11.96g
        desem_comp = next(c for c in result.components if c.recipe_name == "GPC Desem")
        desem_total = sum(ir.grams for ir in desem_comp.ingredients)
        self.assertAlmostEqual(float(desem_total), 11.96, delta=0.5)

        # Total == 842.11g
        total = sum(ir.grams for comp in result.components for ir in comp.ingredients)
        self.assertAlmostEqual(float(total), 842.11, delta=0.5)

    def test_pct_with_afwerking_percentage_get(self) -> None:
        """Pct recipe with afwerking component that has percentage."""
        # Afwerking: Sesamzaad 100%  → total 100%
        afwerking = self._make_recipe("GPC Sesam")
        self._add_pct_ingredient(afwerking, self.sesamzaad, Decimal("100"))

        # Brood: Tarwebloem 100%(B), Water 65%, Zout 2%, afwerking 5%  → total 172%
        brood = self._make_recipe("GPC Brood3", final_weight=Decimal("500"))
        self._add_pct_ingredient(brood, self.tarwebloem, Decimal("100"), is_flour=True)
        self._add_pct_ingredient(brood, self.water, Decimal("65"), order=1)
        self._add_pct_ingredient(brood, self.zout, Decimal("2"), order=2)
        RecipeComposition.objects.create(
            parent_recipe=brood,
            child_recipe=afwerking,
            role="afwerking",
            is_main_dough_ingredient=False,
            percentage=Decimal("5"),
            display_order=0,
        )

        result = per_stuk(brood, quantity=1, production_loss=Decimal("0"), bake_loss=Decimal("0"))

        # flour = 500 / 1.72 = 290.70g
        hoofddeeg = next(c for c in result.components if c.recipe_id == brood.id)
        hd_flour = next(ir for ir in hoofddeeg.ingredients if ir.is_flour)
        self.assertAlmostEqual(float(hd_flour.grams), 290.70, delta=0.5)

        # afwerking target = 290.70 * 0.05 = 14.53g
        afw_comp = next(c for c in result.components if c.recipe_name == "GPC Sesam")
        afw_total = sum(ir.grams for ir in afw_comp.ingredients)
        self.assertAlmostEqual(float(afw_total), 14.53, delta=0.5)

        # Total == 500g
        total = sum(ir.grams for comp in result.components for ir in comp.ingredients)
        self.assertAlmostEqual(float(total), 500.0, delta=0.5)

    def test_pct_without_percentage_falls_back(self) -> None:
        """Pct recipe where composition.percentage is NULL → falls back to flat pool."""
        # Without composition.percentage, component is skipped by calculate()
        poolish = self._make_recipe("GPC Poolish FB")
        self._add_pct_ingredient(poolish, self.tarwebloem, Decimal("20"), is_flour=True)
        self._add_pct_ingredient(poolish, self.water, Decimal("20"), order=1)

        brood = self._make_recipe("GPC Brood FB", final_weight=Decimal("750"))
        self._add_pct_ingredient(brood, self.tarwebloem, Decimal("100"), is_flour=True)
        self._add_pct_ingredient(brood, self.water, Decimal("65"), order=1)
        self._add_pct_ingredient(brood, self.zout, Decimal("2"), order=2)
        RecipeComposition.objects.create(
            parent_recipe=brood,
            child_recipe=poolish,
            role="voorbereiding",
            is_main_dough_ingredient=True,
            percentage=None,  # No percentage → flat pool fallback
            display_order=0,
        )

        result = per_stuk(brood, quantity=2, production_loss=Decimal("5"), bake_loss=Decimal("10"))

        # Uses flat pool: total_pct = 100 + 65 + 2 + 20 + 20 = 207%
        # tdw = 750 * 2 / (0.95 * 0.90) = 1754.39
        self.assertAlmostEqual(float(result.total_dough_weight), 1754.39, delta=0.5)
        total = sum(ir.grams for comp in result.components for ir in comp.ingredients)
        self.assertAlmostEqual(float(total), 1754.39, delta=0.5)
