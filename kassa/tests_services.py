"""Service-tests voor de kassa-app (lost-sale, leftover, gedeeld derving-beeld,
dagafsluiten)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.cache import cache

from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from kassa.models import Leftover, LostSale
from kassa.services.dagafsluiten import relevant_products_for_day, save_dagafsluiten
from kassa.services.derving import derving_per_product
from kassa.services.leftover import leftovers_for_day, set_leftover
from kassa.services.lost_sale import register_lost_sale, undo_lost_sale
from kassa.services.top_categories import top_selling_category_slugs
from orders.models.order import Order
from orders.models.order_line import OrderLine
from production.models import CorrectieRichting, StockCorrection, StockProduction
from products.models import Product, ProductCategory
from recipes.models import Recipe


class LostSaleServiceTests(MadeFlowTestCase):
    def test_register_hoogt_dagteller_op(self) -> None:
        self.assertEqual(register_lost_sale(tenant=self.tenant, actor=self.user), 1)
        self.assertEqual(register_lost_sale(tenant=self.tenant, actor=self.user), 2)
        rij = LostSale.objects.get(tenant=self.tenant, date=date.today())
        self.assertEqual(rij.count, 2)

    def test_undo_verlaagt_niet_onder_nul(self) -> None:
        register_lost_sale(tenant=self.tenant, actor=self.user)
        self.assertEqual(undo_lost_sale(tenant=self.tenant, actor=self.user), 0)
        self.assertEqual(undo_lost_sale(tenant=self.tenant, actor=self.user), 0)

    def test_teller_is_per_dag(self) -> None:
        register_lost_sale(tenant=self.tenant, actor=self.user, on_date=date(2026, 4, 4))
        register_lost_sale(tenant=self.tenant, actor=self.user, on_date=date(2026, 4, 5))
        self.assertEqual(LostSale.objects.filter(tenant=self.tenant).count(), 2)


class LeftoverServiceTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(tenant=self.tenant, name="Volkoren", webshop_order=0)

    def test_set_leftover_slaat_op(self) -> None:
        rij = set_leftover(
            tenant=self.tenant,
            product=self.brood,
            aantal_over=8,
            actor=self.user,
            on_date=date(2026, 4, 4),
        )
        self.assertEqual(rij.aantal_over, 8)

    def test_upsert_overschrijft_zelfde_dag(self) -> None:
        set_leftover(
            tenant=self.tenant,
            product=self.brood,
            aantal_over=8,
            actor=self.user,
            on_date=date(2026, 4, 4),
        )
        set_leftover(
            tenant=self.tenant,
            product=self.brood,
            aantal_over=3,
            actor=self.user,
            on_date=date(2026, 4, 4),
        )
        rijen = leftovers_for_day(tenant=self.tenant, on_date=date(2026, 4, 4))
        self.assertEqual(len(rijen), 1)
        self.assertEqual(rijen[0].aantal_over, 3)

    def test_cross_tenant_product_geweigerd(self) -> None:
        andermans = Product.objects.create(tenant=self.other_tenant, name="Extern", webshop_order=0)
        with self.assertRaises(ValueError):
            set_leftover(tenant=self.tenant, product=andermans, aantal_over=2, actor=self.user)

    def test_negatief_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            set_leftover(tenant=self.tenant, product=self.brood, aantal_over=-1, actor=self.user)


class DervingAggregatieTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(tenant=self.tenant, name="Volkoren", webshop_order=0)
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Volkoren",
            final_weight=Decimal("500"),
            production_loss=Decimal("18.0"),
        )

    def _correctie(self, verschil: int, dag: date) -> None:
        StockCorrection.objects.create(
            tenant=self.tenant,
            product=self.brood,
            recipe=self.recept,
            correction_date=dag,
            geschatte_stand=10,
            gecorrigeerde_stand=10 + verschil,
            verschil=verschil,
            richting=CorrectieRichting.DERVING if verschil < 0 else CorrectieRichting.BIJGEMAAKT,
        )

    def test_telt_leftover_en_stockcorrection_op(self) -> None:
        set_leftover(
            tenant=self.tenant,
            product=self.brood,
            aantal_over=8,
            actor=self.user,
            on_date=date(2026, 4, 4),
        )
        self._correctie(-3, date(2026, 4, 5))  # derving via voorraad-correctie
        totaal = derving_per_product(
            tenant=self.tenant, van=date(2026, 4, 1), tot=date(2026, 4, 30)
        )
        self.assertEqual(totaal[self.brood.id], 11)  # 8 over + 3 correctie-derving

    def test_bijgemaakt_telt_niet_als_derving(self) -> None:
        self._correctie(5, date(2026, 4, 5))  # bijgemaakt, geen derving
        totaal = derving_per_product(
            tenant=self.tenant, van=date(2026, 4, 1), tot=date(2026, 4, 30)
        )
        self.assertEqual(totaal.get(self.brood.id, 0), 0)

    def test_tenant_scoping(self) -> None:
        set_leftover(
            tenant=self.tenant,
            product=self.brood,
            aantal_over=8,
            actor=self.user,
            on_date=date(2026, 4, 4),
        )
        totaal = derving_per_product(
            tenant=self.other_tenant, van=date(2026, 4, 1), tot=date(2026, 4, 30)
        )
        self.assertEqual(totaal, {})


class DagafsluitenServiceTests(FrozenTimeMixin, TwoTenantTestCase):
    """Relevante-set (verkocht + gebakken) en het idempotent wegschrijven."""

    # FrozenTimeMixin: today = woensdag 6 mei 2026.
    TODAY = date(2026, 5, 6)

    def setUp(self) -> None:
        super().setUp()
        self.appelflap = Product.objects.create(
            tenant=self.tenant, name="Appelflap", webshop_order=0
        )
        self.bruinbrood = Product.objects.create(
            tenant=self.tenant, name="Bruinbrood", webshop_order=1
        )

    def _verkoop(self, product: Product, prod_date: date, status: str = "completed") -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=self._fixed_now_minus(0),
            production_date=prod_date,
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=3,
            unit_price=Decimal("1.000000"),
            unit_price_incl=Decimal("1.09"),
            total_price=Decimal("1.00"),
            total_tax=Decimal("0.09"),
        )

    def test_union_verkocht_en_gebakken(self) -> None:
        self._verkoop(self.appelflap, self.TODAY)  # verkocht vandaag
        StockProduction.objects.create(
            tenant=self.tenant, product=self.bruinbrood, production_date=self.TODAY, quantity=12
        )  # los gebakken, niet verkocht: de ergste derving-case
        regels = relevant_products_for_day(tenant=self.tenant)
        self.assertEqual([r.product.pk for r in regels], [self.appelflap.pk, self.bruinbrood.pk])

    def test_geannuleerde_order_telt_niet(self) -> None:
        self._verkoop(self.appelflap, self.TODAY, status="cancelled")
        self.assertEqual(relevant_products_for_day(tenant=self.tenant), [])

    def test_andere_productiedag_telt_niet(self) -> None:
        self._verkoop(self.appelflap, date(2026, 5, 5))  # gisteren
        self.assertEqual(relevant_products_for_day(tenant=self.tenant), [])

    def test_prefill_toont_bestaande_over(self) -> None:
        self._verkoop(self.appelflap, self.TODAY)
        set_leftover(tenant=self.tenant, product=self.appelflap, aantal_over=5, actor=self.user)
        regels = relevant_products_for_day(tenant=self.tenant)
        self.assertEqual(regels[0].aantal_over, 5)

    def test_tenant_scoping(self) -> None:
        StockProduction.objects.create(
            tenant=self.other_tenant,
            product=Product.objects.create(
                tenant=self.other_tenant, name="Extern", webshop_order=0
            ),
            production_date=self.TODAY,
            quantity=4,
        )
        self.assertEqual(relevant_products_for_day(tenant=self.tenant), [])

    def test_save_schrijft_leftover(self) -> None:
        self._verkoop(self.appelflap, self.TODAY)
        geschreven = save_dagafsluiten(
            tenant=self.tenant, overs={self.appelflap.pk: 4}, actor=self.user
        )
        self.assertEqual(geschreven, 1)
        rij = Leftover.objects.get(tenant=self.tenant, date=self.TODAY, product=self.appelflap)
        self.assertEqual(rij.aantal_over, 4)

    def test_save_idempotent_verdubbelt_niet(self) -> None:
        self._verkoop(self.appelflap, self.TODAY)
        save_dagafsluiten(tenant=self.tenant, overs={self.appelflap.pk: 4}, actor=self.user)
        save_dagafsluiten(tenant=self.tenant, overs={self.appelflap.pk: 2}, actor=self.user)
        rijen = Leftover.objects.filter(tenant=self.tenant, product=self.appelflap)
        self.assertEqual(rijen.count(), 1)
        self.assertEqual(rijen.get().aantal_over, 2)

    def test_save_negeert_niet_relevant_product(self) -> None:
        self._verkoop(self.appelflap, self.TODAY)  # alleen appelflap is relevant
        geschreven = save_dagafsluiten(
            tenant=self.tenant, overs={self.bruinbrood.pk: 9}, actor=self.user
        )
        self.assertEqual(geschreven, 0)
        self.assertFalse(
            Leftover.objects.filter(tenant=self.tenant, product=self.bruinbrood).exists()
        )


class TopCategoriesServiceTests(FrozenTimeMixin, TwoTenantTestCase):
    """Meest-verkochte categorieën (ranking op stuks, venster, cache, tenant-scoping)."""

    # FrozenTimeMixin: today = woensdag 6 mei 2026.
    TODAY = date(2026, 5, 6)

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.cat_brood = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood"
        )
        self.cat_zoet = ProductCategory.objects.create(tenant=self.tenant, name="Zoet", slug="zoet")
        self.brood = Product.objects.create(tenant=self.tenant, name="Volkoren", webshop_order=0)
        self.brood.categories.add(self.cat_brood)
        self.taart = Product.objects.create(tenant=self.tenant, name="Appeltaart", webshop_order=1)
        self.taart.categories.add(self.cat_zoet)

    def _verkoop(self, product: Product, qty: int, prod_date: date | None = None) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=self._fixed_now_minus(0),
            production_date=prod_date or self.TODAY,
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=Decimal("1.000000"),
            unit_price_incl=Decimal("1.09"),
            total_price=Decimal("1.00"),
            total_tax=Decimal("0.09"),
        )

    def test_ranking_op_verkochte_stuks(self) -> None:
        self._verkoop(self.brood, 10)
        self._verkoop(self.taart, 3)
        slugs = top_selling_category_slugs(self.tenant, use_cache=False)
        self.assertEqual(slugs, ["brood", "zoet"])

    def test_limit_snijdt_af(self) -> None:
        self._verkoop(self.brood, 10)
        self._verkoop(self.taart, 3)
        slugs = top_selling_category_slugs(self.tenant, limit=1, use_cache=False)
        self.assertEqual(slugs, ["brood"])

    def test_geen_verkoop_geeft_leeg(self) -> None:
        self.assertEqual(top_selling_category_slugs(self.tenant, use_cache=False), [])

    def test_buiten_venster_telt_niet(self) -> None:
        # ~9 weken terug, buiten het 8-weken-venster.
        self._verkoop(self.brood, 10, prod_date=date(2026, 3, 1))
        self.assertEqual(top_selling_category_slugs(self.tenant, use_cache=False), [])

    def test_tenant_scoping(self) -> None:
        self._verkoop(self.brood, 10)
        self.assertEqual(top_selling_category_slugs(self.other_tenant, use_cache=False), [])

    def test_cache_bevriest_uitkomst(self) -> None:
        self._verkoop(self.brood, 10)
        eerste = top_selling_category_slugs(self.tenant)  # zet de cache
        self._verkoop(self.taart, 99)  # nieuwe verkoop na de cache
        self.assertEqual(top_selling_category_slugs(self.tenant), eerste)  # cache blijft staan
        cache.clear()
        self.assertEqual(
            top_selling_category_slugs(self.tenant, use_cache=False), ["zoet", "brood"]
        )
