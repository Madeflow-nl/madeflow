"""De pot in het bulk-pad: dezelfde uitkomst, een vast aantal queries.

De webshop-lijst rekent de beschikbaarheid voor alle producten van een pagina in
een keer uit. Zou de pot daar per product berekend worden, dan staat er een N+1
op een publiek endpoint. Deze tests bewaken beide kanten: hetzelfde antwoord als
het losse pad, en een query-budget dat niet meeschaalt met het aantal producten.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderLine
from production.models import StockProduction
from products.models import DailyCapacityOverride, DoughPool, DoughPoolMember, Product
from products.services.availability import (
    get_availability,
    get_bulk_availability,
    get_capacity_breakdown,
)
from products.services.dough_hold import hold_dough
from products.services.dough_layer import bulk_dough_pool_layers

WOENSDAG = date(2026, 4, 15)


def _schema(kilos: str = "10.000") -> dict[str, object]:
    """Woensdag bakt voor woensdag zelf."""
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": [3]}
    return schema


class _PotBasis(MadeFlowTestCase):
    """Pot van 10 kg met broden van elk 1000 gram deeg."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_schema()
        )

    def _lid(self, naam: str) -> Product:
        product = Product.objects.create(name=naam, tenant=self.tenant)
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        return product

    def _verkoop(self, product: Product, aantal: int) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            pickup_date=WOENSDAG,
            fulfilment_type="pickup",
            status="processing",
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("1.00"),
            total_price=Decimal(aantal),
        )


class BulkPoolLayerTests(_PotBasis):
    """Het bulk-pad geeft hetzelfde antwoord als het losse pad."""

    def test_teller_toont_het_pot_restant(self) -> None:
        brood = self._lid("Desembrood")
        self._verkoop(brood, 4)
        info = get_bulk_availability([brood.pk], WOENSDAG, self.tenant)[brood.pk]
        assert info is not None
        self.assertEqual(info.available, 6)
        self.assertEqual(info.binding_kind, "pool")

    def test_bulk_en_los_pad_geven_hetzelfde(self) -> None:
        """Twee paden naar hetzelfde getal mogen nooit uit elkaar lopen."""
        brood = self._lid("Desembrood")
        pistolet = self._lid("Pistolet")
        self._verkoop(brood, 3)
        StockProduction.objects.create(
            tenant=self.tenant, product=pistolet, production_date=WOENSDAG, quantity=2
        )
        bulk = get_bulk_availability([brood.pk, pistolet.pk], WOENSDAG, self.tenant)
        for product in (brood, pistolet):
            info = bulk[product.pk]
            assert info is not None
            self.assertEqual(info.available, get_availability(product, WOENSDAG, self.tenant))

    def test_product_zonder_eigen_plafond_krijgt_toch_een_teller(self) -> None:
        """Zonder dit valt een pool-lid uit de lijst als 'geen limiet'."""
        brood = self._lid("Desembrood")
        self.assertIsNone(brood.daily_capacity)
        self.assertIsNotNone(get_bulk_availability([brood.pk], WOENSDAG, self.tenant)[brood.pk])

    def test_dag_instelling_en_pot_gelden_samen(self) -> None:
        """De strengste wint; de pot valt niet weg bij een handmatige dag."""
        brood = self._lid("Desembrood")
        DailyCapacityOverride.objects.create(
            product=brood, date=WOENSDAG, capacity=50, tenant=self.tenant
        )
        info = get_bulk_availability([brood.pk], WOENSDAG, self.tenant)[brood.pk]
        assert info is not None
        self.assertEqual(info.available, 10)

    def test_vastgehouden_deeg_gaat_er_af(self) -> None:
        brood = self._lid("Desembrood")
        hold_dough(self.tenant, self.pool.pk, WOENSDAG, "sessie-b", Decimal("3000"))
        info = get_bulk_availability([brood.pk], WOENSDAG, self.tenant)[brood.pk]
        assert info is not None
        self.assertEqual(info.available, 7)

    def test_de_eigen_sessie_telt_niet_tegen_zichzelf(self) -> None:
        brood = self._lid("Desembrood")
        hold_dough(self.tenant, self.pool.pk, WOENSDAG, "sessie-a", Decimal("3000"))
        info = get_bulk_availability([brood.pk], WOENSDAG, self.tenant, "sessie-a")[brood.pk]
        assert info is not None
        self.assertEqual(info.available, 10)

    def test_vlag_uit_levert_geen_pool_laag(self) -> None:
        brood = self._lid("Desembrood")
        self.tenant.dough_pool_enabled = False
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.assertIsNone(get_bulk_availability([brood.pk], WOENSDAG, self.tenant)[brood.pk])


class BulkPoolQueryBudgetTests(_PotBasis):
    """Het query-budget hangt af van het aantal POTTEN, niet van de producten."""

    def test_meer_producten_kosten_niet_meer_queries(self) -> None:
        # Zes, een vast aantal per POT en niet per product. Tot 10 dec 2026
        # waren het er negen: de verdeling over de vakken haalde historie op
        # (sluitingen, verkochte stuks, extra-rijen), maar het vak begrenst
        # niet meer en de laag rekent die verdeling dus ook niet meer uit.
        twee = [self._lid(naam) for naam in ("A", "B")]
        cache.clear()
        with self.assertNumQueries(6):
            bulk_dough_pool_layers(twee, WOENSDAG, self.tenant)

        vier = twee + [self._lid(naam) for naam in ("C", "D")]
        cache.clear()
        with self.assertNumQueries(6):
            bulk_dough_pool_layers(vier, WOENSDAG, self.tenant)

    def test_zonder_pot_kost_de_laag_een_query(self) -> None:
        """Een bakkerij met de vlag aan maar zonder pot betaalt bijna niets."""
        los = Product.objects.create(name="Taart", tenant=self.tenant)
        with self.assertNumQueries(1):
            self.assertEqual(bulk_dough_pool_layers([los], WOENSDAG, self.tenant), {})

    def test_vlag_uit_kost_geen_enkele_query(self) -> None:
        brood = self._lid("Desembrood")
        self.tenant.dough_pool_enabled = False
        self.tenant.save(update_fields=["dough_pool_enabled"])
        with self.assertNumQueries(0):
            self.assertEqual(bulk_dough_pool_layers([brood], WOENSDAG, self.tenant), {})


class BulkPoolTenantTests(TwoTenantTestCase):
    """Een klant ziet nooit het restant van een pot van een andere bakkerij."""

    def test_pot_van_een_andere_bakkerij_telt_niet_mee(self) -> None:
        cache.clear()
        for tenant in (self.tenant, self.other_tenant):
            tenant.dough_pool_enabled = True
            tenant.save(update_fields=["dough_pool_enabled"])
        andere_pool = DoughPool.objects.create(
            name="Wit", tenant=self.other_tenant, bake_schedule=_schema()
        )
        vreemd = Product.objects.create(name="Brood", tenant=self.other_tenant)
        DoughPoolMember.objects.create(
            pool=andere_pool,
            product=vreemd,
            tenant=self.other_tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        eigen = Product.objects.create(name="Brood", tenant=self.tenant)
        self.assertEqual(bulk_dough_pool_layers([eigen], WOENSDAG, self.tenant), {})


class BreakdownPoolRowTests(_PotBasis):
    """De limieten-modal laat zien dat het deeg de rem is, niet een vergeten limiet."""

    def test_de_pot_staat_als_eigen_rij_in_de_breakdown(self) -> None:
        brood = self._lid("Desembrood")
        self._verkoop(brood, 4)
        breakdown = get_capacity_breakdown(brood, WOENSDAG, self.tenant)
        pot = next(laag for laag in breakdown.layers if laag.kind == "pool")
        self.assertEqual(pot.available, 6)
        self.assertEqual(pot.ordered, 4)
        self.assertTrue(pot.binding)
        self.assertEqual(breakdown.effective_available, 6)

    def test_een_strengere_dagcap_wint_van_de_pot(self) -> None:
        brood = self._lid("Desembrood")
        brood.daily_capacity = 3
        brood.save(update_fields=["daily_capacity"])
        breakdown = get_capacity_breakdown(brood, WOENSDAG, self.tenant)
        pot = next(laag for laag in breakdown.layers if laag.kind == "pool")
        self.assertFalse(pot.binding)
        self.assertEqual(breakdown.effective_available, 3)

    def test_de_pot_bindt_ook_naast_een_handmatige_dag_instelling(self) -> None:
        """Zonder deze uitzondering draait de bakker aan de verkeerde knop."""
        brood = self._lid("Desembrood")
        DailyCapacityOverride.objects.create(
            product=brood, date=WOENSDAG, capacity=50, tenant=self.tenant
        )
        breakdown = get_capacity_breakdown(brood, WOENSDAG, self.tenant)
        pot = next(laag for laag in breakdown.layers if laag.kind == "pool")
        self.assertTrue(pot.binding)
        self.assertEqual(breakdown.effective_available, 10)

    def test_zonder_pot_verandert_de_breakdown_niet(self) -> None:
        los = Product.objects.create(name="Taart", tenant=self.tenant, daily_capacity=5)
        breakdown = get_capacity_breakdown(los, WOENSDAG, self.tenant)
        self.assertEqual([laag.kind for laag in breakdown.layers if laag.kind == "pool"], [])
        self.assertEqual(breakdown.effective_available, 5)

    def test_de_breakdown_en_de_teller_geven_hetzelfde_getal(self) -> None:
        """Waarheids-contract: twee paden naar hetzelfde getal."""
        brood = self._lid("Desembrood")
        self._verkoop(brood, 7)
        self.assertEqual(
            get_capacity_breakdown(brood, WOENSDAG, self.tenant).effective_available,
            get_availability(brood, WOENSDAG, self.tenant),
        )


class BulkSplitParentTests(_PotBasis):
    """Ook in het bulk-pad telt een gesplitste bestelling een keer."""

    def test_split_parent_telt_niet_mee_alleen_zijn_kinderen(self) -> None:
        brood = self._lid("Desembrood")
        self._verkoop(brood, 3)
        parent = Order.objects.filter(tenant=self.tenant).latest("pk")
        parent.is_split_parent = True
        parent.save(update_fields=["is_split_parent"])
        self._verkoop(brood, 3)
        kind = Order.objects.filter(tenant=self.tenant).latest("pk")
        kind.split_parent = parent
        kind.save(update_fields=["split_parent"])

        info = get_bulk_availability([brood.pk], WOENSDAG, self.tenant)[brood.pk]
        assert info is not None
        self.assertEqual(info.available, 7)
        self.assertEqual(info.available, get_availability(brood, WOENSDAG, self.tenant))
