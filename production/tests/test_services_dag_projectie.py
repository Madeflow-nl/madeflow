"""Tests voor ``bereken_dag_projectie`` (Fase A5): per-dag lopend saldo + tekort.

Kern: reken-venster != toon-venster (losse dag == volle week voor dezelfde dag),
tekort-vlag op de juiste dag, en vandaag's kassa niet dubbel tellen.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.models import Order, OrderLine
from production.models import StockProduction
from production.services.stock_estimate import (
    bereken_dag_projectie,
    boek_voorraad_correctie,
    bulk_dag_projectie,
)
from products.models import Product
from recipes.constants import Uitgang, VoorraadEenheid
from recipes.models import Recipe

VANDAAG = date(2026, 6, 15)
WEEK = [VANDAAG + timedelta(days=i) for i in range(6)]  # vandaag t/m +5


class DagProjectieTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = self._product("Kokosmakronen")

    def _product(self, name: str) -> Product:
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name=f"Recept {name}",
            houd_voorraad=True,
            uitgang=Uitgang.VERKOOP,
            voorraad_eenheid=VoorraadEenheid.STUKS,
        )
        return Product.objects.create(
            tenant=self.tenant,
            name=name,
            sku=f"SKU-{name}",
            vat_category=self.vat_laag,
            recipe=recipe,
            weight_grams=30,
            is_active=True,
        )

    def _nu(self, stand: int) -> None:
        """Zet de nu-stand via een correctie-ijkpunt op vandaag."""
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.product,
            correction_date=VANDAAG,
            gecorrigeerde_stand=stand,
            actor=self.user,
        )

    def _stock(self, qty: int, when: date) -> None:
        StockProduction.objects.create(
            tenant=self.tenant, product=self.product, production_date=when, quantity=qty
        )

    def _order(self, qty: int, when: date, *, fulfilment_type: str = "pickup") -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=when,
            fulfilment_type=fulfilment_type,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=qty,
            unit_price=Decimal("2.00"),
            total_price=Decimal(str(2 * qty)),
            total_tax=Decimal("0.18"),
        )

    def test_saldo_over_de_week(self) -> None:
        # Spec-voorbeeld: nu 40, +100 productie, -180 verkoop = -40 op het eind.
        self._nu(40)
        self._stock(50, WEEK[1])
        self._stock(50, WEEK[3])
        self._order(80, WEEK[2])
        self._order(100, WEEK[4])
        proj = bereken_dag_projectie(self.tenant, self.product, WEEK, VANDAAG)
        self.assertEqual(proj[WEEK[5]].eindstand, -40)
        self.assertTrue(proj[WEEK[5]].tekort)
        self.assertEqual(proj[WEEK[5]].beschikbaar, 140)
        self.assertEqual(proj[WEEK[5]].verkoop, 180)

    def test_losse_dag_gelijk_aan_volledige_week(self) -> None:
        # Reken-venster != toon-venster: alleen zaterdag tonen geeft hetzelfde
        # getal als de volle week op zaterdag (di t/m vr zitten onzichtbaar erin).
        self._nu(40)
        self._stock(100, WEEK[1])
        self._order(180, WEEK[3])
        alleen_za = bereken_dag_projectie(self.tenant, self.product, [WEEK[5]], VANDAAG)
        volle_week = bereken_dag_projectie(self.tenant, self.product, WEEK, VANDAAG)
        self.assertEqual(alleen_za[WEEK[5]].eindstand, volle_week[WEEK[5]].eindstand)
        self.assertEqual(alleen_za[WEEK[5]].eindstand, -40)

    def test_tekort_vlag_op_juiste_dag(self) -> None:
        self._nu(40)
        self._stock(50, WEEK[1])
        self._stock(50, WEEK[3])
        self._order(80, WEEK[2])
        self._order(100, WEEK[4])
        proj = bereken_dag_projectie(self.tenant, self.product, WEEK, VANDAAG)
        self.assertFalse(proj[WEEK[2]].tekort)  # 40+50-80 = 10
        self.assertTrue(proj[WEEK[4]].tekort)  # 40+100-180 = -40

    def test_vandaag_is_de_nu_stand(self) -> None:
        self._nu(25)
        self._order(99, WEEK[3])  # toekomstige verkoop raakt vandaag niet
        proj = bereken_dag_projectie(self.tenant, self.product, WEEK, VANDAAG)
        self.assertEqual(proj[VANDAAG].eindstand, 25)
        self.assertEqual(proj[VANDAAG].verkoop, 0)

    def test_walk_in_vandaag_niet_dubbel_geteld(self) -> None:
        # Geen correctie: nu-stand = winkelvoorraad(30) - kassa(5) van vandaag = 25.
        # De projectie start op vandaag+1, dus vandaag's kassa telt niet nog eens.
        self._stock(30, VANDAAG)
        self._order(5, VANDAAG, fulfilment_type="counter")
        proj = bereken_dag_projectie(self.tenant, self.product, WEEK, VANDAAG)
        self.assertEqual(proj[VANDAAG].eindstand, 25)
        self.assertEqual(proj[WEEK[1]].eindstand, 25)  # geen beweging morgen

    def test_toekomstige_verkoop_telt_als_verkoop(self) -> None:
        self._nu(50)
        self._order(20, WEEK[2], fulfilment_type="pickup")
        proj = bereken_dag_projectie(self.tenant, self.product, WEEK, VANDAAG)
        self.assertEqual(proj[WEEK[2]].eindstand, 30)
        self.assertEqual(proj[WEEK[2]].verkoop, 20)


class BulkDagProjectieTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.p1 = self._product("Kokosmakronen")
        self.p2 = self._product("Boterkoek")

    def _product(self, name: str, *, tenant: Tenant | None = None) -> Product:
        tenant = tenant or self.tenant
        recipe = Recipe.objects.create(
            tenant=tenant,
            name=f"Recept {name}",
            houd_voorraad=True,
            uitgang=Uitgang.VERKOOP,
            voorraad_eenheid=VoorraadEenheid.STUKS,
        )
        return Product.objects.create(
            tenant=tenant,
            name=name,
            sku=f"SKU-{name}",
            vat_category=self.vat_laag if tenant == self.tenant else self.other_vat_laag,
            recipe=recipe,
            weight_grams=30,
            is_active=True,
        )

    def _stock(
        self, product: Product, qty: int, when: date, *, tenant: Tenant | None = None
    ) -> None:
        StockProduction.objects.create(
            tenant=tenant or self.tenant, product=product, production_date=when, quantity=qty
        )

    def _order(self, product: Product, qty: int, when: date) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=when,
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=Decimal("2.00"),
            total_price=Decimal(str(2 * qty)),
            total_tax=Decimal("0.18"),
        )

    def test_bulk_gelijk_aan_per_product(self) -> None:
        self._stock(self.p1, 40, VANDAAG)  # nu-stand p1 = 40
        self._stock(self.p1, 10, WEEK[2])
        self._order(self.p1, 25, WEEK[3])
        self._stock(self.p2, 12, VANDAAG)
        self._order(self.p2, 5, WEEK[1])
        bulk = bulk_dag_projectie(self.tenant, WEEK, VANDAAG)
        for product in (self.p1, self.p2):
            per_product = bereken_dag_projectie(self.tenant, product, WEEK, VANDAAG)
            for dag in WEEK:
                self.assertEqual(
                    bulk[product.id][dag].eindstand,
                    per_product[dag].eindstand,
                    msg=f"bulk != per-product voor {product.name} op {dag}",
                )

    def test_query_count_schaalt_niet_met_producten(self) -> None:
        for i in range(4):
            p = self._product(f"Extra{i}")
            self._stock(p, 10, VANDAAG)
            self._order(p, 3, WEEK[2])
        # Begrensd en constant: onafhankelijk van het aantal producten (geen N+1).
        # 7 = product-ids + bulk-nu-stand-snapshot (4) + 2 projectie-aggregates.
        with self.assertNumQueries(7):
            bulk_dag_projectie(self.tenant, WEEK, VANDAAG)

    def test_bulk_tenant_isolatie(self) -> None:
        ander = self._product("Andermans", tenant=self.other_tenant)
        self._stock(ander, 99, VANDAAG, tenant=self.other_tenant)
        self._stock(self.p1, 7, VANDAAG)
        bulk = bulk_dag_projectie(self.tenant, WEEK, VANDAAG)
        self.assertIn(self.p1.id, bulk)
        self.assertNotIn(ander.id, bulk)
