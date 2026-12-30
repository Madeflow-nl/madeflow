"""Tests voor de trace-service (sourcing C10): terug (product->leveringen) + vooruit.

Bevroren "vandaag" = 2026-05-06 (FrozenTimeMixin); de leveringen/producties hieronder
liggen rond mei 2026 zodat de FIFO-vensters deterministisch zijn.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.constants import ORDER_STATUS_COMPLETED
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import Product, VatCategory
from recipes.models import Ingredient, Recipe, RecipeIngredient
from sourcing.models import Levering, Leveringsregel, LeveringStatus, Supplier
from sourcing.services.trace import trace_terug, trace_vooruit


class TraceTestMixin:
    tenant: Tenant
    customer: Customer
    vat_laag: VatCategory
    bloem: Ingredient
    zout: Ingredient
    recipe: Recipe
    product: Product

    def _bouw_bio_product(self) -> None:
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="Bio Tarwebloem", is_organic=True
        )
        self.zout = Ingredient.objects.create(tenant=self.tenant, name="Zeezout", is_organic=False)
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Bio Volkoren", final_weight=Decimal("1000")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.zout,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Bio Volkorenbrood",
            sku="BIOVK",
            is_active=True,
            weight_grams=1000,
            recipe=self.recipe,
            vat_category=self.vat_laag,
        )

    def _levering(self, datum: date, *, status: str = LeveringStatus.BEVESTIGD) -> Levering:
        supplier = Supplier.objects.create(tenant=self.tenant, name=f"Meneba {datum}")
        levering = Levering.objects.create(
            tenant=self.tenant, supplier=supplier, leveringsdatum=datum, status=status
        )
        Leveringsregel.objects.create(
            levering=levering,
            ingredient=self.bloem,
            ruwe_naam="Tarwebloem",
            hoeveelheid=Decimal("25"),
            eenheid="kg",
            is_organic=True,
        )
        return levering

    def _productie(self, datum: date, qty: int) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            status=ORDER_STATUS_COMPLETED,
            production_date=datum,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
        )


class TraceTerugTests(TraceTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._bouw_bio_product()

    def test_conservatief_venster_dekkende_plus_vorige(self) -> None:
        self._levering(date(2026, 5, 1))
        self._levering(date(2026, 5, 12))

        result = trace_terug(self.tenant, self.product, date(2026, 5, 14))

        bloem = next(i for i in result.ingredienten if i.ingredient_id == self.bloem.id)
        self.assertTrue(bloem.is_organic)
        # Dekkende levering (12 mei, laatste <= bakdag) + de conservatieve vorige (1 mei).
        self.assertEqual(
            [lev.leveringsdatum for lev in bloem.leveringen], [date(2026, 5, 12), date(2026, 5, 1)]
        )
        self.assertTrue(bloem.leveringen[0].dekt_bakdag)
        self.assertFalse(bloem.leveringen[1].dekt_bakdag)

    def test_niet_bio_ingredient_zonder_leveringen(self) -> None:
        self._levering(date(2026, 5, 1))

        result = trace_terug(self.tenant, self.product, date(2026, 5, 14))

        zout = next(i for i in result.ingredienten if i.ingredient_id == self.zout.id)
        self.assertFalse(zout.is_organic)
        self.assertEqual(zout.leveringen, [])

    def test_alleen_leveringen_tot_en_met_bakdag(self) -> None:
        self._levering(date(2026, 5, 1))
        self._levering(date(2026, 5, 20))  # ná de bakdag -> niet meetellen

        result = trace_terug(self.tenant, self.product, date(2026, 5, 10))

        bloem = next(i for i in result.ingredienten if i.ingredient_id == self.bloem.id)
        self.assertEqual([lev.leveringsdatum for lev in bloem.leveringen], [date(2026, 5, 1)])


class TraceVooruitTests(TraceTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._bouw_bio_product()

    def test_venster_tot_volgende_levering_en_geraakte_producten(self) -> None:
        eerste = self._levering(date(2026, 5, 1))
        self._levering(date(2026, 5, 12))  # de volgende levering = venster-eind
        self._productie(date(2026, 5, 5), qty=8)  # in venster [1, 12]
        self._productie(date(2026, 5, 20), qty=3)  # ná het venster -> niet

        result = trace_vooruit(self.tenant, eerste)

        bloem = next(i for i in result.ingredienten if i.ingredient_id == self.bloem.id)
        self.assertEqual(bloem.venster_start, date(2026, 5, 1))
        self.assertEqual(bloem.venster_eind, date(2026, 5, 12))
        self.assertEqual([p.product_id for p in bloem.producten], [self.product.id])
        self.assertEqual(bloem.producten[0].aantal, 8)

    def test_open_venster_zonder_volgende_levering(self) -> None:
        laatste = self._levering(date(2026, 5, 1))

        result = trace_vooruit(self.tenant, laatste)

        bloem = next(i for i in result.ingredienten if i.ingredient_id == self.bloem.id)
        self.assertIsNone(bloem.venster_eind)  # open: geen volgende levering


class TraceViaIngekochtIngredientTests(TraceTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    """Het recept gebruikt een deel (eigeel), de levering staat op het geheel (eieren)."""

    def setUp(self) -> None:
        super().setUp()
        self._bouw_bio_product()
        # De levering blijft op ``self.bloem`` staan; het recept gebruikt voortaan het deel.
        self.deel = Ingredient.objects.create(
            tenant=self.tenant,
            name="Deel van bio tarwebloem (test)",
            is_organic=True,
            telt_in_massabalans_als=self.bloem,
        )
        RecipeIngredient.objects.filter(recipe=self.recipe, ingredient=self.bloem).update(
            ingredient=self.deel
        )

    def test_terug_vindt_de_levering_van_het_ingekochte_ingredient(self) -> None:
        levering = self._levering(date(2026, 5, 1))

        result = trace_terug(self.tenant, self.product, date(2026, 5, 5))

        deel = next(i for i in result.ingredienten if i.ingredient_id == self.deel.id)
        self.assertEqual([ref.levering_id for ref in deel.leveringen], [levering.id])

    def test_vooruit_vindt_het_product_dat_het_deel_gebruikt(self) -> None:
        levering = self._levering(date(2026, 5, 1))
        self._productie(date(2026, 5, 5), qty=8)

        result = trace_vooruit(self.tenant, levering)

        geheel = next(i for i in result.ingredienten if i.ingredient_id == self.bloem.id)
        self.assertEqual([p.product_id for p in geheel.producten], [self.product.id])


class TraceReceptVanDeOuderTests(TraceTestMixin, FrozenTimeMixin, TwoTenantTestCase):
    """R8b2: een variant zonder eigen recept rekent met het recept van zijn ouder (tot R8b2: leeg)."""

    def setUp(self) -> None:
        super().setUp()
        self._bouw_bio_product()
        self.variant = Product.objects.create(
            tenant=self.tenant,
            name="Bio Volkorenbrood half",
            sku="BIOVK-H",
            is_active=True,
            weight_grams=500,
            parent=self.product,
            variant_name="Half",
            vat_category=self.vat_laag,
        )

    def _gram(self, product: Product) -> dict[int, Decimal]:
        uit = trace_terug(self.tenant, product, date(2026, 5, 5))
        return {i.ingredient_id: i.gram_per_stuk for i in uit.ingredienten}

    def test_terug_grammen_per_stuk_via_het_ouderrecept(self) -> None:
        ouder = self._gram(self.product)
        variant = self._gram(self.variant)

        self.assertEqual(set(variant), {self.bloem.id, self.zout.id})
        for ingredient_id, gram in ouder.items():
            self.assertAlmostEqual(variant[ingredient_id], gram / 2, delta=Decimal("0.01"))

    def test_product_zonder_gewicht_blijft_leeg(self) -> None:
        Product.objects.filter(pk=self.variant.pk).update(weight_grams=None)
        self.variant.refresh_from_db()

        self.assertEqual(self._gram(self.variant), {})

    def test_vooruit_noemt_de_variant(self) -> None:
        levering = self._levering(date(2026, 5, 1))
        self.product = self.variant  # ``_productie`` bestelt ``self.product``
        self._productie(date(2026, 5, 5), qty=6)

        result = trace_vooruit(self.tenant, levering)

        bloem = next(i for i in result.ingredienten if i.ingredient_id == self.bloem.id)
        self.assertEqual(
            [(p.product_id, p.aantal) for p in bloem.producten], [(self.variant.id, 6)]
        )

    def test_ouder_van_een_andere_bakkerij_geeft_niets(self) -> None:
        vreemd = Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd brood",
            sku="VR1",
            weight_grams=1000,
            recipe=Recipe.objects.create(
                tenant=self.other_tenant, name="Vreemd", final_weight=Decimal("1000")
            ),
            vat_category=self.other_vat_laag,
        )
        Product.objects.filter(pk=self.variant.pk).update(parent=vreemd)
        self.variant.refresh_from_db()

        self.assertEqual(self._gram(self.variant), {})
