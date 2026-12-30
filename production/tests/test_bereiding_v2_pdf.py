"""Tests voor de dagkaart-context builder.

Dekt de pijplijn ProductionContext, enrich, PreparationContext, group_families
en build_dagkaart_context. De context voedt sinds het werkvel de kop en de
totalenstrook; het tekenwerk zelf wordt getest in test_bereiding_v2_werkvel.py.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.test_base import MadeFlowTestCase
from production.dataclasses import (
    CategoryData,
    DagkaartContext,
    DayQuantities,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.recipe_integration import enrich_context_with_recipes
from production.services.dagkaart_context import build_dagkaart_context
from production.services.family_grouping import group_families
from production.services.preparation import build_preparation_context
from products.models import Product, VatCategory
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient


class DagkaartTestBase(MadeFlowTestCase):
    """Shared setup: seeded ingredients, builders voor recepten/producten/contexts."""

    def setUp(self) -> None:
        super().setUp()
        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")},
        )[0]
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.day = date(2026, 3, 18)

    def _basisdeeg(self, name: str) -> Recipe:
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name=name,
            final_weight=Decimal("500"),
            is_active=True,
            prep_time_hours=12,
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

    def _wrapper_with_basisdeeg(self, name: str, basisdeeg: Recipe) -> Recipe:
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
            percentage=Decimal("60"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeComposition.objects.create(
            parent_recipe=recipe,
            child_recipe=basisdeeg,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("80"),
            display_order=0,
        )
        return recipe

    def _product(self, name: str, recipe: Recipe, weight_grams: int = 500) -> Product:
        return Product.objects.create(
            name=name,
            sku=f"DK-{name}",
            is_active=True,
            vat_category=self.vat,
            recipe=recipe,
            weight_grams=weight_grams,
            tenant=self.tenant,
        )

    def _make_production_ctx(self, rows: list[tuple[Product, int]]) -> ProductionContext:
        product_datas: list[ProductData] = []
        for product, qty in rows:
            product_datas.append(
                ProductData(
                    product_id=product.id,
                    product_name=product.name,
                    has_recipe=product.recipe_id is not None,
                    weight_grams=product.weight_grams,
                    per_day={self.day: DayQuantities(order_qty=qty, stock_qty=0, total=qty)},
                    grand_total=TotalData(order=qty, stock=0, total=qty),
                )
            )
        return ProductionContext(
            days=[self.day],
            categories=[
                CategoryData(
                    name="Brood",
                    display_order=0,
                    products=product_datas,
                    day_totals={self.day: TotalData()},
                    category_grand_total=TotalData(),
                )
            ],
            day_totals={self.day: TotalData()},
            grand_total=TotalData(),
        )

    def _pipeline(self, rows: list[tuple[Product, int]]) -> DagkaartContext:
        prod_ctx = self._make_production_ctx(rows)
        enrich_context_with_recipes(prod_ctx, self.tenant)
        prep_ctx = build_preparation_context(prod_ctx, self.day, self.day, self.tenant.name)
        families = group_families(prep_ctx, self.tenant)
        return build_dagkaart_context(prod_ctx, prep_ctx, families, self.tenant)


class DagkaartProductsTests(DagkaartTestBase):
    """Productlijst is gesorteerd op deeggewicht, descending."""

    def test_products_sorted_by_dough_weight_desc(self) -> None:
        small = self._basisdeeg("DK-Klein")
        big = self._basisdeeg("DK-Groot")
        p_small = self._product("DK-Klein", small, weight_grams=300)
        p_big = self._product("DK-Groot", big, weight_grams=1000)

        dag = self._pipeline([(p_small, 4), (p_big, 6)])

        self.assertGreater(len(dag.products), 0)
        weights = [p.dough_weight_g for p in dag.products]
        self.assertEqual(weights, sorted(weights, reverse=True))
        self.assertEqual(dag.products[0].product_name, "DK-Groot")

    def test_summary_totals_match_products(self) -> None:
        recipe = self._basisdeeg("DK-Simpel")
        product = self._product("DK-Simpel", recipe, weight_grams=500)

        dag = self._pipeline([(product, 8)])

        self.assertEqual(dag.summary.product_count, 1)
        self.assertEqual(dag.summary.total_pieces, 8)
        self.assertGreater(dag.summary.total_dough_kg, Decimal("0"))


class DagkaartIngredientBreakdownTests(DagkaartTestBase):
    """Afweeglijst bevat ingrediënt-totalen met per-familie 'waarvan' uitsplitsing."""

    def test_ingredient_breakdown_per_family(self) -> None:
        # Multi-product familie (DK-Basis: basisdeeg-target + wrapper)
        basis = self._basisdeeg("DK-Basis")
        wrapped = self._wrapper_with_basisdeeg("DK-Wrapped", basis)
        p_direct = self._product("DK-Basisbrood", basis)
        p_wrapped = self._product("DK-Wrapped", wrapped)
        # Losse 1-product familie (aparte basisdeeg)
        loose = self._basisdeeg("DK-Loose")
        p_loose = self._product("DK-Loose", loose)

        dag = self._pipeline([(p_direct, 4), (p_wrapped, 4), (p_loose, 6)])

        bloem_group = next((g for g in dag.ingredient_groups if g.category == "bloem"), None)
        self.assertIsNotNone(bloem_group)
        assert bloem_group is not None
        tarwebloem = next((i for i in bloem_group.ingredients if i.name == "Tarwebloem"), None)
        self.assertIsNotNone(tarwebloem)
        assert tarwebloem is not None
        labels = {b.label for b in tarwebloem.breakdown}
        # Elke familie krijgt eigen label (multi én losse). Geen 'N losse recepten'-aggregatie.
        self.assertIn("DK-Basis", labels)
        self.assertIn(
            "DK-Loose",
            labels,
            f"Losse families moeten met eigen label verschijnen; kreeg {labels}",
        )

    def test_breakdown_sums_to_total(self) -> None:
        basis = self._basisdeeg("DK-Basis2")
        wrapped_a = self._wrapper_with_basisdeeg("DK-WrapA", basis)
        wrapped_b = self._wrapper_with_basisdeeg("DK-WrapB", basis)
        p_a = self._product("DK-WrapA", wrapped_a)
        p_b = self._product("DK-WrapB", wrapped_b)

        dag = self._pipeline([(p_a, 5), (p_b, 10)])

        for group in dag.ingredient_groups:
            for ing in group.ingredients:
                if not ing.breakdown:
                    continue
                breakdown_sum = sum((b.amount_g for b in ing.breakdown), Decimal("0"))
                self.assertEqual(
                    breakdown_sum,
                    ing.total_g,
                    f"Breakdown sum {breakdown_sum} != total {ing.total_g} voor {ing.name}",
                )


class DagkaartProcessClusterTests(DagkaartTestBase):
    """Procesvolgorde-clusters groeperen secties op type (Desems/Voordegen/Hoofddegen/...)."""

    def test_process_clusters_deduplicate_and_group_by_role(self) -> None:
        basis = self._basisdeeg("DK-SharedDesem")
        wrapped_a = self._wrapper_with_basisdeeg("DK-PA", basis)
        wrapped_b = self._wrapper_with_basisdeeg("DK-PB", basis)
        p_a = self._product("DK-PA", wrapped_a)
        p_b = self._product("DK-PB", wrapped_b)

        dag = self._pipeline([(p_a, 3), (p_b, 4)])

        # Er moet minstens een Hoofddegen-cluster zijn.
        cluster_labels = [c.label for c in dag.process_clusters]
        self.assertIn("Hoofddegen", cluster_labels)
        # Geen dubbele labels binnen een cluster.
        for cluster in dag.process_clusters:
            self.assertEqual(len(cluster.steps), len(set(cluster.steps)))
