"""Tests for production recipe integration service."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    ProductionRecipeData,
    RecipeProductData,
    TotalData,
)
from production.recipe_integration import enrich_context_with_recipes
from products.models import Product, VatCategory
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)


class RecipeIntegrationTestBase(TestCase):
    """Shared setup for recipe integration tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")},
        )[0]

        # Seeded ingredients
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

    def _make_simple_recipe(self, name: str = "Testbrood") -> Recipe:
        """Create a simple recipe with 3 ingredients."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name=name,
            final_weight=Decimal("500"),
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
            ingredient=self.zout,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )
        return recipe

    def _make_product(
        self,
        name: str = "Brood",
        recipe: Recipe | None = None,
        weight_grams: int | None = 500,
    ) -> Product:
        """Create a product optionally linked to a recipe."""
        return Product.objects.create(
            name=name,
            sku=f"TEST-{name}",
            is_active=True,
            vat_category=self.vat,
            recipe=recipe,
            weight_grams=weight_grams,
            tenant=self.tenant,
        )

    def _make_ctx(self, products: list[tuple[Product, int]]) -> ProductionContext:
        """Build a minimal ProductionContext with given products and quantities."""
        day = date(2026, 3, 18)
        product_datas: list[ProductData] = []
        for product, qty in products:
            product_datas.append(
                ProductData(
                    product_id=product.id,
                    product_name=product.name,
                    has_recipe=product.recipe_id is not None,
                    weight_grams=product.weight_grams,
                    per_day={day: DayQuantities(order_qty=qty, stock_qty=0, total=qty)},
                    grand_total=TotalData(order=qty, stock=0, total=qty),
                )
            )
        return ProductionContext(
            days=[day],
            categories=[
                CategoryData(
                    name="Test",
                    display_order=0,
                    products=product_datas,
                    day_totals={day: TotalData()},
                    category_grand_total=TotalData(),
                )
            ],
            day_totals={day: TotalData()},
            grand_total=TotalData(),
        )


class SimpleRecipeTests(RecipeIntegrationTestBase):
    """Tests for simple recipe integration."""

    def test_product_with_simple_recipe(self) -> None:
        """Product with a simple recipe gets recipe_data with ingredients."""
        recipe = self._make_simple_recipe()
        product = self._make_product(recipe=recipe)
        ctx = self._make_ctx([(product, 10)])

        enrich_context_with_recipes(ctx, self.tenant)

        pd = ctx.categories[0].products[0]
        self.assertIsNotNone(pd.recipe_data)
        assert pd.recipe_data is not None
        self.assertIsInstance(pd.recipe_data, RecipeProductData)
        self.assertEqual(pd.recipe_data.recipe_name, "Testbrood")
        self.assertEqual(pd.recipe_data.quantity, 10)
        self.assertGreater(len(pd.recipe_data.ingredients), 0)

        # Check ingredient names are present
        names = [i.name for i in pd.recipe_data.ingredients]
        self.assertIn("Tarwebloem", names)
        self.assertIn("Water / H2O", names)
        self.assertIn("Zout", names)

    def test_product_without_recipe(self) -> None:
        """Product without a recipe keeps recipe_data as None."""
        product = self._make_product(recipe=None)
        ctx = self._make_ctx([(product, 10)])

        enrich_context_with_recipes(ctx, self.tenant)

        pd = ctx.categories[0].products[0]
        self.assertIsNone(pd.recipe_data)

    def test_product_without_weight_grams_warning(self) -> None:
        """Product with recipe but no weight_grams generates a warning."""
        recipe = self._make_simple_recipe()
        product = self._make_product(recipe=recipe, weight_grams=None)
        ctx = self._make_ctx([(product, 10)])

        enrich_context_with_recipes(ctx, self.tenant)

        pd = ctx.categories[0].products[0]
        self.assertIsNone(pd.recipe_data)
        self.assertEqual(len(ctx.warnings), 1)
        self.assertIn("stuksgewicht", ctx.warnings[0].message)
        self.assertEqual(ctx.warnings[0].product_name, product.name)

    def test_recipe_calc_error_warning(self) -> None:
        """Circular reference in calculate() generates a warning, no crash."""
        # Create circular reference: a → b → a
        recipe_a = Recipe.objects.create(
            tenant=self.tenant, name="Cirkel A", final_weight=Decimal("500"), is_active=True
        )
        recipe_b = Recipe.objects.create(
            tenant=self.tenant, name="Cirkel B", final_weight=Decimal("500"), is_active=True
        )
        RecipeIngredient.objects.create(
            recipe=recipe_a,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe_b,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=recipe_a,
            child_recipe=recipe_b,
            role="voorbereiding",
            percentage=Decimal("50"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=recipe_b,
            child_recipe=recipe_a,
            role="voorbereiding",
            percentage=Decimal("50"),
            display_order=0,
        )
        product = self._make_product(name="Fout", recipe=recipe_a)
        ctx = self._make_ctx([(product, 10)])

        enrich_context_with_recipes(ctx, self.tenant)

        pd = ctx.categories[0].products[0]
        self.assertIsNone(pd.recipe_data)
        self.assertEqual(len(ctx.warnings), 1)
        self.assertIn("mislukt", ctx.warnings[0].message)

    def test_loss_percentage_applied(self) -> None:
        """Loss percentages from recipe are applied to ingredient weights."""
        recipe = self._make_simple_recipe(name="Met marge")
        recipe.production_loss = Decimal("5")
        recipe.bake_loss = Decimal("5")
        recipe.save()
        product = self._make_product(name="Marge", recipe=recipe)
        ctx = self._make_ctx([(product, 10)])

        enrich_context_with_recipes(ctx, self.tenant)

        pd = ctx.categories[0].products[0]
        self.assertIsNotNone(pd.recipe_data)
        assert pd.recipe_data is not None

        # With 10% margin, total dough = 500g * 10 * 1.10 = 5500g
        # Without margin it would be 5000g
        # So total ingredient grams should be > 5000
        total_grams = sum(i.amount_grams for i in pd.recipe_data.ingredients)
        self.assertGreater(total_grams, Decimal("5000"))

    def test_ingredient_categories_populated(self) -> None:
        """Each IngredientData has the correct category from the Ingredient model."""
        recipe = self._make_simple_recipe()
        product = self._make_product(recipe=recipe)
        ctx = self._make_ctx([(product, 10)])

        enrich_context_with_recipes(ctx, self.tenant)

        pd = ctx.categories[0].products[0]
        assert pd.recipe_data is not None
        ing_map = {i.name: i for i in pd.recipe_data.ingredients}

        self.assertEqual(ing_map["Tarwebloem"].category, "bloem")
        self.assertEqual(ing_map["Water / H2O"].category, "vloeistof")
        self.assertEqual(ing_map["Zout"].category, "zout")


class AggregationTests(RecipeIntegrationTestBase):
    """Tests for ingredient aggregation across multiple products."""

    def test_ingredient_totals_across_products(self) -> None:
        """ingredient_totals sums the same ingredient across multiple products."""
        recipe_a = self._make_simple_recipe(name="Brood A")
        recipe_b = self._make_simple_recipe(name="Brood B")
        product_a = self._make_product(name="Product A", recipe=recipe_a)
        product_b = self._make_product(name="Product B", recipe=recipe_b)
        ctx = self._make_ctx([(product_a, 10), (product_b, 5)])

        enrich_context_with_recipes(ctx, self.tenant)

        self.assertIsNotNone(ctx.recipe_data)
        assert ctx.recipe_data is not None
        self.assertIsInstance(ctx.recipe_data, ProductionRecipeData)

        # Both recipes use Tarwebloem, so it should be aggregated
        self.assertIn("Tarwebloem", ctx.recipe_data.ingredient_totals)

        # Product A uses 10 pieces, Product B uses 5 pieces (same recipe)
        # So Tarwebloem for A should be double that of B
        # Total should equal A + B
        pd_a = ctx.categories[0].products[0].recipe_data
        pd_b = ctx.categories[0].products[1].recipe_data
        assert pd_a is not None
        assert pd_b is not None
        a_bloem = next(i for i in pd_a.ingredients if i.name == "Tarwebloem")
        b_bloem = next(i for i in pd_b.ingredients if i.name == "Tarwebloem")

        expected_total = a_bloem.amount_grams + b_bloem.amount_grams
        self.assertEqual(ctx.recipe_data.ingredient_totals["Tarwebloem"], expected_total)

    def test_ingredient_totals_by_category(self) -> None:
        """ingredient_totals_by_category groups ingredients by category."""
        recipe = self._make_simple_recipe()
        product = self._make_product(recipe=recipe)
        ctx = self._make_ctx([(product, 10)])

        enrich_context_with_recipes(ctx, self.tenant)

        assert ctx.recipe_data is not None
        by_cat = ctx.recipe_data.ingredient_totals_by_category
        self.assertIn("bloem", by_cat)
        self.assertIn("vloeistof", by_cat)
        self.assertIn("zout", by_cat)

        # Bloem category should contain Tarwebloem
        bloem_names = [name for name, _ in by_cat["bloem"]]
        self.assertIn("Tarwebloem", bloem_names)

    def test_empty_context_no_recipes(self) -> None:
        """Empty context (no products with recipes) gets empty recipe data."""
        product = self._make_product(recipe=None)
        ctx = self._make_ctx([(product, 10)])

        enrich_context_with_recipes(ctx, self.tenant)

        self.assertIsNotNone(ctx.recipe_data)
        assert ctx.recipe_data is not None
        self.assertEqual(ctx.recipe_data.ingredient_totals, {})
        self.assertEqual(ctx.recipe_data.ingredient_totals_by_category, {})


class ComposedRecipeTests(RecipeIntegrationTestBase):
    """Tests for composed (nested) recipe integration."""

    def test_composed_recipe_nested_ingredients(self) -> None:
        """Composed recipe correctly includes nested ingredients."""
        # Child recipe: voordeeg
        voordeeg = Recipe.objects.create(
            tenant=self.tenant,
            name="Voordeeg",
            final_weight=Decimal("200"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=voordeeg,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=voordeeg,
            ingredient=self.water,
            percentage=Decimal("80"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

        # Parent recipe: composed bread
        brood = Recipe.objects.create(
            tenant=self.tenant,
            name="Samengesteld brood",
            final_weight=Decimal("500"),
            is_active=True,
        )
        RecipeComposition.objects.create(
            parent_recipe=brood,
            child_recipe=voordeeg,
            role="voorbereiding",
            percentage=Decimal("100"),
            display_order=0,
        )

        product = self._make_product(name="Samengesteld", recipe=brood)
        ctx = self._make_ctx([(product, 10)])

        enrich_context_with_recipes(ctx, self.tenant)

        pd = ctx.categories[0].products[0]
        self.assertIsNotNone(pd.recipe_data)
        assert pd.recipe_data is not None

        # Should include ingredients from the child recipe
        names = [i.name for i in pd.recipe_data.ingredients]
        self.assertIn("Tarwebloem", names)
        self.assertIn("Water / H2O", names)


class ProductWeightTests(RecipeIntegrationTestBase):
    """Test that calculate() uses product.weight_grams, not recipe.final_weight."""

    def test_product_weight_differs_from_recipe(self) -> None:
        """Product weight_grams (400g) is used, not recipe final_weight (500g)."""
        recipe = self._make_simple_recipe()  # final_weight=500
        # Verlies expliciet op 0 pinnen: deze test isoleert de gewichtskeuze
        # (product vs recept), niet de verlies-cascade (gedekt in C2-tests).
        recipe.production_loss = Decimal("0")
        recipe.bake_loss = Decimal("0")
        recipe.save(update_fields=["production_loss", "bake_loss"])
        product = self._make_product(recipe=recipe, weight_grams=400)
        ctx = self._make_ctx([(product, 1)])

        enrich_context_with_recipes(ctx, self.tenant)

        pd = ctx.categories[0].products[0]
        self.assertIsNotNone(pd.recipe_data)
        assert pd.recipe_data is not None

        total_grams = sum(i.amount_grams for i in pd.recipe_data.ingredients)
        # 1 piece × 400g = 400g target. Ingredients: 100% + 65% + 2% = 167%.
        # flour = 400 / 1.67 ≈ 239.52, total ≈ 400g
        self.assertAlmostEqual(float(total_grams), 400.0, delta=1.0)


class ComposedWithAfwerkingTests(RecipeIntegrationTestBase):
    """Test composed recipe with voorbereiding + afwerking components."""

    def test_voorbereiding_and_afwerking_both_included(self) -> None:
        """Both voorbereiding and afwerking ingredients appear in the result."""
        # Voorbereiding: poolish
        poolish = Recipe.objects.create(
            tenant=self.tenant, name="Poolish", final_weight=Decimal("200"), is_active=True
        )
        RecipeIngredient.objects.create(
            recipe=poolish,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=poolish,
            ingredient=self.water,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=1,
        )

        # Afwerking: topping
        topping = Recipe.objects.create(
            tenant=self.tenant, name="Topping", final_weight=Decimal("50"), is_active=True
        )
        sesamzaad, _ = Ingredient.objects.get_or_create(
            tenant=self.tenant, name="Sesamzaad", defaults={"category": "overig"}
        )
        RecipeIngredient.objects.create(
            recipe=topping,
            ingredient=sesamzaad,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=0,
        )

        # Parent recipe with own ingredients + both components
        brood = Recipe.objects.create(
            tenant=self.tenant,
            name="Brood met alles",
            final_weight=Decimal("500"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=brood,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=brood,
            ingredient=self.water,
            percentage=Decimal("60"),
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=brood,
            ingredient=self.zout,
            percentage=Decimal("2"),
            is_flour=False,
            display_order=2,
        )
        RecipeComposition.objects.create(
            parent_recipe=brood,
            child_recipe=poolish,
            role="voorbereiding",
            percentage=Decimal("30"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=brood,
            child_recipe=topping,
            role="afwerking",
            percentage=Decimal("5"),
            display_order=1,
        )

        product = self._make_product(name="Alles brood", recipe=brood, weight_grams=500)
        ctx = self._make_ctx([(product, 10)])

        enrich_context_with_recipes(ctx, self.tenant)

        pd = ctx.categories[0].products[0]
        self.assertIsNotNone(pd.recipe_data)
        assert pd.recipe_data is not None

        names = [i.name for i in pd.recipe_data.ingredients]
        # Main dough ingredients
        self.assertIn("Tarwebloem", names)
        self.assertIn("Water / H2O", names)
        self.assertIn("Zout", names)
        # Afwerking ingredient
        self.assertIn("Sesamzaad", names)

        # Sesamzaad should have positive grams
        sesamzaad_data = next(i for i in pd.recipe_data.ingredients if i.name == "Sesamzaad")
        self.assertGreater(sesamzaad_data.amount_grams, 0)

        # Context-level totals should include all ingredients
        assert ctx.recipe_data is not None
        self.assertIn("Sesamzaad", ctx.recipe_data.ingredient_totals)
