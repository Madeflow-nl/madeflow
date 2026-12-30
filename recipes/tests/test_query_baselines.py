"""Query count baselines for recipe hot-path endpoints.

These tests establish query budgets for endpoints that are frequently
called. If a refactor introduces an N+1 regression, these tests catch it.

Baselines are intentionally generous (upper bounds, not exact counts)
to avoid brittleness while still catching regressions.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.recipe_calc import calculate


class CalculateQueryBaselineTests(MadeFlowTestCase):
    """Query baselines for calculate()."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="QBL Tarwebloem", category="bloem"
        )
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="QBL Water", category="vloeistof"
        )
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="QBL Brood",
            final_weight=Decimal("1000"),
            production_loss=Decimal("5"),
            bake_loss=Decimal("10"),
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            is_flour=True,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            is_flour=False,
        )

    def test_calculate_simple_recipe_query_budget(self) -> None:
        """calculate() for a simple recipe should use a bounded number of queries."""
        with self.assertNumQueries(2):
            result = calculate(
                self.recipe,
                quantity=1,
                stuksgewicht=Decimal("1000"),
                production_loss=Decimal("5"),
                bake_loss=Decimal("10"),
            )
        self.assertGreater(result.total_dough_weight, 0)


class CalculateWithComponentsQueryBaselineTests(MadeFlowTestCase):
    """Query baseline for composed recipe calculation."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="QBL2 Tarwebloem", category="bloem"
        )
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="QBL2 Water", category="vloeistof"
        )

        self.voordeeg = Recipe.objects.create(
            tenant=self.tenant, name="QBL2 Voordeeg", prep_time_hours=12
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            is_flour=True,
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=self.water,
            percentage=Decimal("100"),
            is_flour=False,
        )

        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="QBL2 Brood",
            final_weight=Decimal("1000"),
            production_loss=Decimal("5"),
            bake_loss=Decimal("10"),
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            is_flour=True,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            is_flour=False,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.recipe,
            child_recipe=self.voordeeg,
            role="voorbereiding",
            percentage=Decimal("30"),
        )

    def test_composed_recipe_query_budget(self) -> None:
        """calculate() with a voorbereiding component should stay within budget."""
        with self.assertNumQueries(4):
            result = calculate(
                self.recipe,
                quantity=1,
                stuksgewicht=Decimal("1000"),
                production_loss=Decimal("5"),
                bake_loss=Decimal("10"),
            )
        self.assertGreater(len(result.components), 1)


class SearchEndpointQueryBaselineTests(MadeFlowTestCase):
    """Query baseline for recipe search endpoint."""

    def setUp(self) -> None:
        super().setUp()
        for i in range(5):
            Recipe.objects.create(
                tenant=self.tenant,
                name=f"QBL Zoekrecept {i}",
                final_weight=Decimal("500"),
                batch_g=Decimal("500"),  # gevuld zoals na R3 (R16f rekent op de batch)
            )

    def test_search_query_budget(self) -> None:
        """GET /recipes/api/recipes/?q=QBL should stay within budget.

        42 queries for 5 recipes = N+1 in serialization (existing, tracked).
        Budget is set as upper bound to catch regressions.
        """
        # Permanente intrekking: drie vaste generatiequeries, onafhankelijk van aantallen.
        # 45 -> 40 (7 dec 2026): de bakkerij komt mee met het recept (variantvoorstel).
        with self.assertNumQueries(40):
            response = self.client.get("/recipes/api/recipes/", {"q": "QBL"})
        self.assertEqual(response.status_code, 200)

    def test_search_returns_results(self) -> None:
        """Search should find test recipes."""
        response = self.client.get("/recipes/api/recipes/", {"q": "QBL Zoekrecept"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertGreater(len(data), 0)


class BerekenQueryBaselineTests(MadeFlowTestCase):
    """Eén rekenweg (COMMIT_R2b): ``bereken(Standaardbatch)`` vraagt niet meer dan het rekenblad,
    en de werkvelbundel via ``bereken_product`` evenveel als ervoor (gemeten 8 dec 2026)."""

    def test_standaardbatch_niet_meer_dan_het_rekenblad(self) -> None:
        from recipes.services.calc.batch_vullen import vul_batch_g
        from recipes.services.calc.bereken import Standaardbatch, bereken
        from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
        from recipes.tests.harnas.vormen import bouw_vormen

        vormen = bouw_vormen(self.tenant)
        # Rekenblad gemeten: gewoon 7, variant 9, genest 11; bereken: 4, 6, 8 (R2). Sinds R5 op
        # ``batch_g`` (zoals elk recept na R3 die heeft): 2, 4, 6.
        for naam, budget in (("01_pct", 2), ("31_variant_pct", 4), ("16_genest", 6)):
            leg_rekenwijze_vast(vormen[naam])
            vul_batch_g(vormen[naam])
            with self.subTest(vorm=naam), self.assertNumQueries(budget):
                bereken(vormen[naam], Standaardbatch())

    def test_werkvelbundel_met_drie_producten(self) -> None:
        from datetime import date

        from production.dataclasses import (
            CategoryData,
            DayQuantities,
            ProductData,
            ProductionContext,
            TotalData,
        )
        from production.services.batch_preparation import build_product_calculation_bundle
        from products.models import Product

        dag = date(2026, 9, 2)
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="QBL Batch",
            final_weight=Decimal("100"),
            default_quantity=10,
            batch_invoer=True,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem"),
            percentage=Decimal("100"),
            amount_grams=Decimal("1000"),
            input_mode="gram",
            is_flour=True,
        )

        def product(naam: str, **velden: object) -> Product:
            basis: dict[str, object] = {"weight_grams": 100, "is_active": True}
            return Product.objects.create(
                tenant=self.tenant,
                name=naam,
                sku=f"QBL-{naam}",
                vat_category=self.vat_laag,
                **{**basis, **velden},
            )

        batch = product("Batch", recipe=self.recipe, stuks_per_batch=10)
        stuk = product("Stuk", recipe=self.recipe)
        variant = product("Variant", parent=stuk, variant_name="Klein", weight_grams=50)
        rijen = [
            ProductData(
                product_id=p.id,
                product_name=p.name,
                has_recipe=True,
                weight_grams=p.weight_grams,
                per_day={dag: DayQuantities(order_qty=12, total=12)},
                grand_total=TotalData(order=12, total=12),
                parent_id=p.parent_id,
                is_variant=p.parent_id is not None,
            )
            for p in (batch, stuk, variant)
        ]
        ctx = ProductionContext(
            days=[dag],
            categories=[CategoryData("Brood", 0, rijen, {dag: TotalData()}, TotalData())],
            day_totals={dag: TotalData()},
            grand_total=TotalData(),
        )
        with self.assertNumQueries(WERKVEL_DRIE_PRODUCTEN):
            bundel = build_product_calculation_bundle(ctx, complete_batches=True)
        self.assertEqual(len(bundel.results), 3)


# Gemeten vóór en na COMMIT_R2b (8 dec 2026): gelijk.
WERKVEL_DRIE_PRODUCTEN = 7
