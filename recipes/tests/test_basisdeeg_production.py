"""Tests for bereidingsoverzicht integration with basisdeeg wrapper recipes."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.test_base import MadeFlowTestCase
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.services.preparation import build_preparation_context
from products.models import Product, VatCategory
from recipes.constants import ComponentRole
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)


class BasisdeegPreparationTests(MadeFlowTestCase):
    """Tests for bereidingsoverzicht with basisdeeg wrapper recipes."""

    def setUp(self) -> None:
        super().setUp()

        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")},
        )[0]

        # Ingredients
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

        # Recipe: Spelt Volkoren Deeg (basisdeeg)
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

        # Wrapper recipes
        self.brood1_recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Brood 1",
            final_weight=Decimal("900"),
        )
        RecipeComposition.objects.create(
            parent_recipe=self.brood1_recipe,
            child_recipe=self.spelt_deeg,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("100"),
            display_order=0,
        )

        self.brood2_recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Brood 2",
            final_weight=Decimal("900"),
        )
        RecipeComposition.objects.create(
            parent_recipe=self.brood2_recipe,
            child_recipe=self.spelt_deeg,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("90"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.brood2_recipe,
            child_recipe=self.soaker,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("10"),
            display_order=1,
        )

        # Products
        self.product1 = Product.objects.create(
            name="Brood 1",
            sku="TEST-B1",
            is_active=True,
            vat_category=self.vat,
            recipe=self.brood1_recipe,
            weight_grams=900,
            tenant=self.tenant,
        )
        self.product2 = Product.objects.create(
            name="Brood 2",
            sku="TEST-B2",
            is_active=True,
            vat_category=self.vat,
            recipe=self.brood2_recipe,
            weight_grams=900,
            tenant=self.tenant,
        )

        self.date_from = date(2026, 3, 26)
        self.date_to = date(2026, 3, 26)

    def _make_ctx(self, products: list[tuple[Product, int]]) -> ProductionContext:
        """Build a minimal ProductionContext with given products and quantities."""
        day = self.date_from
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

    def test_basisdeeg_on_production_page(self) -> None:
        """Basisdeeg sections appear on production page, not preparation page."""
        prod_ctx = self._make_ctx([(self.product1, 10), (self.product2, 5)])
        ctx = build_preparation_context(prod_ctx, self.date_from, self.date_to, "Test Bakkerij")

        # Collect section labels per page
        prep_labels = {s.label for s in ctx.preparation_sections}
        prod_labels = {s.label for s in ctx.production_sections}

        # Basisdeeg (Spelt Volkoren Deeg) on production page
        self.assertIn("Spelt Volkoren Deeg", prod_labels)
        self.assertNotIn("Spelt Volkoren Deeg", prep_labels)

        # Desem (voorbereiding) on preparation page
        self.assertIn("Desem", prep_labels)

        # Soaker with prep_time appears on both pages (prep + ref on production)
        self.assertIn("Soaker", prep_labels)

    def test_wrapper_section_filtered(self) -> None:
        """Empty wrapper sections (role=None, no ingredients) are not shown."""
        prod_ctx = self._make_ctx([(self.product1, 10)])
        ctx = build_preparation_context(prod_ctx, self.date_from, self.date_to, "Test Bakkerij")

        # Wrapper recipe name should NOT appear as a section
        all_labels = {s.label for s in ctx.preparation_sections} | {
            s.label for s in ctx.production_sections
        }
        self.assertNotIn("Brood 1", all_labels)

        # But basisdeeg and desem should be present
        self.assertIn("Spelt Volkoren Deeg", all_labels)
        self.assertIn("Desem", all_labels)

    def test_normal_hoofddeeg_not_filtered(self) -> None:
        """Normal hoofddeeg sections (role=None WITH ingredients) are preserved."""
        # Create a normal recipe (not a wrapper)
        normal_recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Normaal Brood",
            final_weight=Decimal("500"),
        )
        RecipeIngredient.objects.create(
            recipe=normal_recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=normal_recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        normal_product = Product.objects.create(
            name="Normaal Brood",
            sku="TEST-NB",
            is_active=True,
            vat_category=self.vat,
            recipe=normal_recipe,
            weight_grams=500,
            tenant=self.tenant,
        )

        prod_ctx = self._make_ctx([(normal_product, 10)])
        ctx = build_preparation_context(prod_ctx, self.date_from, self.date_to, "Test Bakkerij")

        # Normal hoofddeeg should appear on production page
        prod_labels = {s.label for s in ctx.production_sections}
        self.assertIn("Normaal Brood", prod_labels)

    def test_shared_basisdeeg_grouped(self) -> None:
        """Two products sharing same basisdeeg appear in one section."""
        prod_ctx = self._make_ctx([(self.product1, 10), (self.product2, 5)])
        ctx = build_preparation_context(prod_ctx, self.date_from, self.date_to, "Test Bakkerij")

        # Spelt Volkoren Deeg should appear exactly once in production sections
        basisdeeg_sections = [
            s for s in ctx.production_sections if s.label == "Spelt Volkoren Deeg"
        ]
        self.assertEqual(len(basisdeeg_sections), 1)

        # That section should have data for both products
        section = basisdeeg_sections[0]
        non_none = [c for c in section.components if c is not None]
        self.assertEqual(len(non_none), 2)
