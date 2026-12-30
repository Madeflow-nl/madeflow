"""Integratietests voor de batchbewuste production-calc-adapter."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.test_base import TwoTenantTestCase
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.services.batch_preparation import build_product_calculation_bundle
from production.services.preparation import compute_product_calculation_bundle
from products.models import Product
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.productgewicht import kies_hele_batches


class BatchPreparationTests(TwoTenantTestCase):
    day = date(2026, 9, 2)

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")

    def _recipe(
        self,
        name: str,
        *,
        batch: bool = True,
        weight: Decimal = Decimal("142.86"),
    ) -> Recipe:
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name=name,
            final_weight=weight,
            batch_g=weight * 42,  # gevuld zoals na R3; per batch rekent het werkvel erop (R16f)
            default_quantity=42,
            batch_invoer=batch,
            production_loss=0,
            bake_loss=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.bloem,
            percentage=100,
            amount_grams=weight * 42,
            input_mode="gram",
            is_flour=True,
        )
        return recipe

    def _product(
        self,
        name: str,
        recipe: Recipe | None,
        *,
        weight: int = 143,
        parent: Product | None = None,
    ) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=name,
            sku=f"BATCH-{name}",
            vat_category=self.vat_laag,
            recipe=recipe,
            weight_grams=weight,
            parent=parent,
            variant_name="Variant" if parent else "",
            is_active=True,
        )
        kies_hele_batches(product)  # zoals koppelen (R14a)
        return product

    def _context(self, *items: tuple[Product, int]) -> ProductionContext:
        products = [
            ProductData(
                product_id=p.id,
                product_name=p.name,
                has_recipe=p.recipe_id is not None
                or (p.parent is not None and p.parent.recipe_id is not None),
                weight_grams=p.weight_grams,
                per_day={self.day: DayQuantities(order_qty=qty, total=qty)},
                grand_total=TotalData(order=qty, total=qty),
                parent_id=p.parent_id,
                is_variant=p.parent_id is not None,
            )
            for p, qty in items
        ]
        return ProductionContext(
            days=[self.day],
            categories=[CategoryData("Koek", 0, products, {self.day: TotalData()}, TotalData())],
            day_totals={self.day: TotalData()},
            grand_total=TotalData(),
        )

    def test_meer_dagen_rondt_elke_dag_af_zoals_het_werkvel(self) -> None:
        """Koude blik dff5e9997, laag 4: de planningsmatrix rondde de week in één keer af (di 3 + do 5
        = 1 plaat), het werkvel en de massabalans per dag (2 platen)."""
        product = self._product("Boterkoek", self._recipe("Boterkoek"))
        di, do = self.day, date(2026, 9, 4)
        ctx = self._context((product, 8))
        ctx.days = [di, do]
        ctx.categories[0].products[0].per_day = {
            di: DayQuantities(order_qty=3, total=3),
            do: DayQuantities(order_qty=5, total=5),
        }
        bundel = build_product_calculation_bundle(ctx, complete_batches=True)
        self.assertEqual(
            (bundel.batch_plans[product.id].batch_count, bundel.results[product.id].quantity),
            (2, 84),
        )
        # Per stuk blijft het de som.
        per_stuk = build_product_calculation_bundle(ctx)
        self.assertEqual(per_stuk.results[product.id].quantity, 8)

    def test_42_and_43_ignore_the_142_86_versus_143_rounding(self) -> None:
        product = self._product("Boterkoek", self._recipe("Boterkoek"))
        one = build_product_calculation_bundle(self._context((product, 42)), complete_batches=True)
        two = build_product_calculation_bundle(self._context((product, 43)), complete_batches=True)

        self.assertEqual(
            (one.batch_plans[product.id].batch_count, one.results[product.id].quantity),
            (1, 42),
        )
        self.assertEqual(
            (two.batch_plans[product.id].batch_count, two.results[product.id].quantity),
            (2, 84),
        )
        one_grams = one.results[product.id].components[0].ingredients[0].grams
        two_grams = two.results[product.id].components[0].ingredients[0].grams
        self.assertEqual(two_grams, one_grams * 2)

    def test_non_batch_and_default_mode_keep_product_weight(self) -> None:
        product = self._product("Gewoon", self._recipe("Gewoon", batch=False), weight=501)
        batch_mode = build_product_calculation_bundle(
            self._context((product, 2)), complete_batches=True
        )
        default = build_product_calculation_bundle(self._context((product, 2)))

        self.assertEqual(batch_mode.batch_plans, {})
        self.assertEqual(batch_mode.results[product.id].piece_weight, Decimal("501"))
        self.assertEqual(default.results[product.id].piece_weight, Decimal("501"))

    def test_twee_producten_aan_een_batchrecept_plannen_elk_hele_batches(self) -> None:
        """PLAN_RECEPT_STUK_OF_BATCH besluit 1a: Boterkoek 42 per batch, rond 4 per batch."""
        batch_recipe = self._recipe("Batchbasis")
        vierkant = self._product("Koek vierkant", batch_recipe)
        rond = self._product("Koek rond", batch_recipe)
        # Beide met een eigen aantal; zonder eigen aantal geldt de regel van main (test hieronder).
        Product.objects.filter(pk=vierkant.pk).update(stuks_per_batch=42)
        Product.objects.filter(pk=rond.pk).update(stuks_per_batch=4)
        vierkant.refresh_from_db()
        rond.refresh_from_db()
        kies_hele_batches(vierkant)
        kies_hele_batches(rond)
        bundel = build_product_calculation_bundle(
            self._context((vierkant, 43), (rond, 5)), complete_batches=True
        )
        self.assertEqual(
            [
                (bundel.batch_plans[p.id].batch_count, bundel.results[p.id].quantity)
                for p in (vierkant, rond)
            ],
            [(2, 84), (2, 8)],
        )
        # Zelfde deeg per batch: 42 x 142,86 g = 4 x 1500,03 g.
        self.assertEqual(bundel.results[rond.id].piece_weight, Decimal("1500.03"))
        deeg = [
            bundel.results[p.id].components[0].ingredients[0].grams
            / bundel.batch_plans[p.id].batch_count
            for p in (vierkant, rond)
        ]
        self.assertAlmostEqual(float(deeg[0]), float(deeg[1]), delta=0.2)

    def test_een_product_zonder_eigen_aantal_rekent_als_voorheen(self) -> None:
        product = self._product("Boterkoek leeg", self._recipe("Boterkoek leeg"))
        bundel = build_product_calculation_bundle(
            self._context((product, 43)), complete_batches=True
        )
        self.assertEqual(bundel.results[product.id].piece_weight, Decimal("142.86"))
        self.assertEqual(bundel.batch_plans[product.id].planned_quantity, 84)

    def test_meer_producten_zonder_eigen_aantal_rekenen_per_stuk_zoals_main(self) -> None:
        """Koude blik 5 dec 2026: Kokosmakroon (100 klein van 12 g + 13 Rochers van 102 g) woog
        op feature 13.639 g in plaats van 1.863 g. Zonder eigen stuks_per_batch rekent elk product
        met zijn eigen gewicht per stuk, precies als main."""
        batch_recipe = self._recipe("Kokosbasis")
        klein = self._product("Kokos klein", batch_recipe, weight=12)
        groot = self._product("Kokos groot", batch_recipe, weight=102)
        # Zoals migratie 0097 ze vastlegde: beide gekoppeld, dan de regel (R14a). Het eerst
        # gekoppelde product hield anders zijn keuze van toen het nog alleen stond.
        kies_hele_batches(klein)
        bundel = build_product_calculation_bundle(
            self._context((klein, 100), (groot, 13)), complete_batches=True
        )
        self.assertEqual(bundel.batch_plans, {})
        self.assertEqual(
            [
                (bundel.results[p.id].quantity, bundel.results[p.id].piece_weight)
                for p in (klein, groot)
            ],
            [(100, Decimal("12")), (13, Decimal("102"))],
        )
        deeg = sum(bundel.results[p.id].components[0].ingredients[0].grams for p in (klein, groot))
        self.assertAlmostEqual(float(deeg), 100 * 12 + 13 * 102, delta=1)

    def test_variant_zonder_eigen_aantal_rekent_per_stuk_zoals_main(self) -> None:
        batch_recipe = self._recipe("Batchbasis")
        parent = self._product("Hoofdproduct", batch_recipe)
        variant = self._product("Maat", None, weight=400, parent=parent)
        bundel = build_product_calculation_bundle(
            self._context((variant, 22)), complete_batches=True
        )
        self.assertEqual(bundel.batch_plans, {})
        self.assertEqual(bundel.results[variant.id].quantity, 22)
        self.assertEqual(bundel.results[variant.id].piece_weight, Decimal("400"))

    def test_zonder_eigen_aantal_en_zonder_productgewicht_slaat_over_zoals_main(self) -> None:
        product = self._product("Leeg gewicht", self._recipe("Leeg gewicht"))
        Product.objects.filter(pk=product.pk).update(weight_grams=None)
        product.refresh_from_db()
        ctx = self._context((product, 42))
        self.assertEqual(build_product_calculation_bundle(ctx, complete_batches=True).results, {})
        self.assertEqual(len(ctx.warnings), 1)

    def test_per_batch_met_eigen_aantal_heeft_geen_productgewicht_nodig(self) -> None:
        product = self._product("Zonder gewicht", self._recipe("Zonder gewicht"))
        Product.objects.filter(pk=product.pk).update(weight_grams=None, stuks_per_batch=42)
        product.refresh_from_db()
        kies_hele_batches(product)
        ctx = self._context((product, 42))
        bundel = build_product_calculation_bundle(ctx, complete_batches=True)
        self.assertEqual(bundel.results[product.id].quantity, 42)
        self.assertEqual(ctx.warnings, [])
        # Per stuk (zonder batchmodus) blijft het gewicht van het product nodig.
        ctx = self._context((product, 42))
        self.assertEqual(build_product_calculation_bundle(ctx).results, {})
        self.assertEqual(len(ctx.warnings), 1)

    def test_variant_onder_een_batchrecept_plant_hele_batches(self) -> None:
        """Besluit 3a: een variant telt als product, met zijn eigen aantal per batch."""
        batch_recipe = self._recipe("Batchbasis")
        parent = self._product("Hoofdproduct", batch_recipe)
        variant = self._product("Maat", None, weight=400, parent=parent)
        Product.objects.filter(pk=variant.pk).update(stuks_per_batch=21)
        variant.refresh_from_db()
        kies_hele_batches(variant)
        bundel = build_product_calculation_bundle(
            self._context((variant, 22)), complete_batches=True
        )
        self.assertEqual(bundel.batch_plans[variant.id].batch_count, 2)
        self.assertEqual(bundel.results[variant.id].quantity, 42)
        self.assertEqual(bundel.results[variant.id].piece_weight, Decimal("285.72"))

    def test_nested_and_other_tenant_stay_outside_scope(self) -> None:
        batch_recipe = self._recipe("Batchbasis")
        wrapper_recipe = self._recipe("Wrapper", batch=False, weight=Decimal("500"))
        RecipeComposition.objects.create(
            parent_recipe=wrapper_recipe,
            child_recipe=batch_recipe,
            role=ComponentRole.VOORBEREIDING,
            percentage=20,
        )
        wrapper = self._product("Wrapperproduct", wrapper_recipe, weight=500)
        excluded = build_product_calculation_bundle(
            self._context((wrapper, 43)), complete_batches=True
        )
        self.assertEqual(excluded.batch_plans, {})
        self.assertEqual(excluded.results[wrapper.id].quantity, 43)

        other_recipe = Recipe.objects.create(
            tenant=self.other_tenant,
            name="Andere batch",
            batch_invoer=True,
            default_quantity=42,
        )
        other = Product.objects.create(
            tenant=self.other_tenant,
            name="Andere koek",
            sku="OTHER-BATCH",
            vat_category=self.other_vat_laag,
            recipe=other_recipe,
        )
        self.assertNotIn(other.id, excluded.results)

    def test_invalid_batch_size_fails_closed(self) -> None:
        recipe = self._recipe("Kapotte batch")
        Recipe.objects.filter(id=recipe.id).update(default_quantity=0)
        product = self._product("Kapotte batch", recipe)
        ctx = self._context((product, 43))

        bundle = build_product_calculation_bundle(ctx, complete_batches=True)

        self.assertEqual((bundle.results, bundle.batch_plans), ({}, {}))
        self.assertEqual(len(ctx.warnings), 1)

    def test_batch_mode_adds_no_queries_and_calculates_once(self) -> None:
        product = self._product("Querykoek", self._recipe("Querykoek"))
        with CaptureQueriesContext(connection) as normal_queries:
            build_product_calculation_bundle(self._context((product, 43)), complete_batches=False)
        with CaptureQueriesContext(connection) as batch_queries:
            with patch(
                "production.services.batch_preparation.calculate",
                wraps=__import__("recipes.services.recipe_calc", fromlist=["calculate"]).calculate,
            ) as spy:
                build_product_calculation_bundle(
                    self._context((product, 43)), complete_batches=True
                )

        self.assertEqual(len(batch_queries), len(normal_queries))
        self.assertEqual(spy.call_count, 1)

        wrapped = compute_product_calculation_bundle(self._context((product, 43)))
        self.assertEqual(wrapped.batch_plans[product.id].planned_quantity, 84)

    def test_bundel_vraagt_het_werkvel_aan_bereken_product(self) -> None:
        """Eén rekenweg (ADR-0028): de keuze per stuk of hele batches staat in bereken_product."""
        from recipes.services.calc import bereken

        product = self._product("Ingang", self._recipe("Ingang"))
        with patch(
            "production.services.batch_preparation.bereken_product",
            wraps=bereken.bereken_product,
        ) as ingang:
            bundel = build_product_calculation_bundle(
                self._context((product, 43)), complete_batches=True
            )
        ingang.assert_called_once()
        self.assertEqual(bundel.batch_plans[product.id].planned_quantity, 84)

    def test_product_van_een_andere_bakkerij_wordt_overgeslagen_met_waarschuwing(self) -> None:
        recept = self._recipe("Eigen basis")
        vreemd = Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd",
            sku="BATCH-VREEMD",
            vat_category=self.other_vat_laag,
            recipe=recept,
            weight_grams=143,
        )
        ctx = self._context((vreemd, 3))
        self.assertEqual(build_product_calculation_bundle(ctx).results, {})
        self.assertEqual(len(ctx.warnings), 1)

    def test_planning_toont_dezelfde_batches_en_hetzelfde_deeg_als_het_werkvel(self) -> None:
        """K17 (R8b1): matrix en bereidingscontext rekenen met de bundel van het werkvel; een
        batchproduct in hele batches, een per-stukproduct op zijn eigen gewicht (zoals vóór R8b1).
        """
        from production.recipe_integration import enrich_context_with_recipes
        from production.services.preparation import build_preparation_context

        batch = self._product("Plaatkoek", self._recipe("Plaatkoek"))
        stuk = self._product("Brood", self._recipe("Brood", batch=False), weight=501)
        bestelling = ((batch, 43), (stuk, 2))
        werkvel = build_product_calculation_bundle(
            self._context(*bestelling), complete_batches=True
        )

        matrix = enrich_context_with_recipes(self._context(*bestelling), self.tenant)
        bereiding = build_preparation_context(self._context(*bestelling), self.day, self.day, "B")

        gepland = {p.product_id: p for c in matrix.categories for p in c.products}
        for product in (batch, stuk):
            recept_data = gepland[product.id].recipe_data
            assert recept_data is not None
            self.assertEqual(recept_data.quantity, werkvel.results[product.id].quantity)
        per_product = {p.product_id: p for p in bereiding.products}
        self.assertEqual(per_product[batch.id].batch_count, 2)
        self.assertEqual(
            per_product[batch.id].portioneergewicht_g,
            round(werkvel.results[batch.id].total_dough_weight),
        )
        self.assertIsNone(per_product[stuk.id].batch_count)
        self.assertEqual(per_product[stuk.id].portion_weight_g, 501)
