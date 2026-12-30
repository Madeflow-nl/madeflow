"""Tests voor ``bereken_voorraad_saldo`` (stock_estimate, Fase A2).

Kern-invariant (tripwire): kassa/toonbankverkoop telt als AFNAME, niet als
verse productie. Vergeet je dat, dan zou toonbankverkoop later als derving
worden weggeboekt.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from production.models import StockProduction
from production.services.stock_estimate import (
    bereken_voorraad_saldo,
    boek_voorraad_correctie,
    bulk_nu_stand,
    bulk_voorraad_delen,
    geschatte_stand_op,
)
from products.models import Product
from products.services.capacity_counting import COUNTABLE_STATUSES
from recipes.constants import Uitgang, VoorraadEenheid
from recipes.models import Recipe

WINDOW_START = date(2026, 6, 1)
WINDOW_END = date(2026, 6, 30)
PROD_DAG = date(2026, 6, 15)


class StockEstimateTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = self._voorraad_product("Kokosmakronen")

    # ── helpers ──────────────────────────────────────────────────────
    def _voorraad_product(
        self,
        name: str,
        *,
        houd_voorraad: bool = True,
        uitgang: str = Uitgang.VERKOOP,
        tenant: Tenant | None = None,
    ) -> Product:
        tenant = tenant or self.tenant
        eenheid = VoorraadEenheid.GRAM if uitgang == Uitgang.VERBRUIK else VoorraadEenheid.STUKS
        recipe = Recipe.objects.create(
            tenant=tenant,
            name=f"Recept {name}",
            houd_voorraad=houd_voorraad,
            uitgang=uitgang,
            voorraad_eenheid=eenheid,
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

    def _stock(self, product: Product, qty: int, *, tenant: Tenant | None = None) -> None:
        StockProduction.objects.create(
            tenant=tenant or self.tenant,
            product=product,
            production_date=PROD_DAG,
            quantity=qty,
        )

    def _order_line(
        self,
        product: Product,
        qty: int,
        *,
        fulfilment_type: str,
        status: str = "completed",
        tenant: Tenant | None = None,
        customer: Customer | None = None,
    ) -> None:
        tenant = tenant or self.tenant
        order = Order.objects.create(
            tenant=tenant,
            customer=customer or (self.customer if tenant == self.tenant else self.other_customer),
            status=status,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=PROD_DAG,
            fulfilment_type=fulfilment_type,
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=Decimal("2.00"),
            total_price=Decimal(str(2 * qty)),
            total_tax=Decimal("0.18"),
        )

    # ── tests ────────────────────────────────────────────────────────
    def test_winkelvoorraad_telt_op(self) -> None:
        self._stock(self.product, 30)
        saldo = bereken_voorraad_saldo(self.tenant, WINDOW_START, WINDOW_END)
        self.assertEqual(saldo[self.product.id], 30)

    def test_kassa_verkoop_telt_af_niet_als_derving(self) -> None:
        # 30 gebakken voor de toonbank, 5 via de kassa verkocht -> 25 op de plank.
        # Zou de kassa NIET meetellen, dan bleef de stand 30 en werd 5 als derving
        # weggeboekt bij de eerstvolgende correctie.
        self._stock(self.product, 30)
        self._order_line(self.product, 5, fulfilment_type="counter")
        saldo = bereken_voorraad_saldo(self.tenant, WINDOW_START, WINDOW_END)
        self.assertEqual(saldo[self.product.id], 25)

    def test_bestel_order_telt_ook_af_unified_pool(self) -> None:
        # Unified pool: een afhaal/webshop-order put uit dezelfde pot als de
        # toonbank. 30 gebakken, 10 besteld voor afhaal -> 20 blijft over.
        self._stock(self.product, 30)
        self._order_line(self.product, 10, fulfilment_type="pickup")
        saldo = bereken_voorraad_saldo(self.tenant, WINDOW_START, WINDOW_END)
        self.assertEqual(saldo[self.product.id], 20)

    def test_alle_kanalen_samen_trekken_af(self) -> None:
        # Webshop + afhaal + kassa putten allemaal uit de pot.
        self._stock(self.product, 30)
        self._order_line(self.product, 4, fulfilment_type="pickup")
        self._order_line(self.product, 3, fulfilment_type="delivery")
        self._order_line(self.product, 5, fulfilment_type="counter")
        saldo = bereken_voorraad_saldo(self.tenant, WINDOW_START, WINDOW_END)
        self.assertEqual(saldo[self.product.id], 18)

    def test_alleen_opt_in_verkoop_artikelen(self) -> None:
        geen_opt_in = self._voorraad_product("Stokbrood", houd_voorraad=False)
        verbruik = self._voorraad_product("Amandelspijs", uitgang=Uitgang.VERBRUIK)
        self._stock(geen_opt_in, 40)
        self._stock(verbruik, 40)
        saldo = bereken_voorraad_saldo(self.tenant, WINDOW_START, WINDOW_END)
        self.assertNotIn(geen_opt_in.id, saldo)
        self.assertNotIn(verbruik.id, saldo)

    def test_product_zonder_recept_levert_geen_stand(self) -> None:
        kaal = Product.objects.create(
            tenant=self.tenant,
            name="Losse koek",
            sku="SKU-LOS",
            vat_category=self.vat_laag,
            recipe=None,
            is_active=True,
        )
        self.assertNotIn(kaal.id, bereken_voorraad_saldo(self.tenant, WINDOW_START, WINDOW_END))

    def test_tenant_isolatie(self) -> None:
        # Andere tenant heeft eigen voorraad + kassa; mag niet lekken.
        ander_product = self._voorraad_product("Makronen B", tenant=self.other_tenant)
        self._stock(ander_product, 99, tenant=self.other_tenant)
        self._order_line(ander_product, 9, fulfilment_type="counter", tenant=self.other_tenant)
        self._stock(self.product, 30)
        saldo = bereken_voorraad_saldo(self.tenant, WINDOW_START, WINDOW_END)
        self.assertEqual(saldo, {self.product.id: 30})
        self.assertNotIn(ander_product.id, saldo)

    def test_fail_closed_zonder_data_is_nul(self) -> None:
        # Kwalificerend product zonder enige beweging: saldo 0, geen crash.
        saldo = bereken_voorraad_saldo(self.tenant, WINDOW_START, WINDOW_END)
        self.assertEqual(saldo[self.product.id], 0)

    def test_verkoop_buiten_venster_telt_niet_mee(self) -> None:
        self._stock(self.product, 30)
        # Kassa-verkoop ver na het venster.
        laat = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=date(2026, 12, 1),
            fulfilment_type="counter",
        )
        OrderLine.objects.create(
            order=laat,
            product=self.product,
            quantity=5,
            unit_price=Decimal("2.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        saldo = bereken_voorraad_saldo(self.tenant, WINDOW_START, WINDOW_END)
        self.assertEqual(saldo[self.product.id], 30)


class _BulkBase(TwoTenantTestCase):
    """Gedeelde fixtures voor de bulk-paden op de telkern."""

    OP_DATUM = date(2026, 6, 30)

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
            tenant=tenant or self.tenant,
            product=product,
            production_date=when,
            quantity=qty,
        )

    def _verkoop(
        self, product: Product, qty: int, when: date, *, status: str = "completed"
    ) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=when,
            fulfilment_type="counter",
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=Decimal("2.00"),
            total_price=Decimal(str(2 * qty)),
            total_tax=Decimal("0.18"),
        )


class BulkNuStandTests(_BulkBase):
    """De bulk-nu-stand: zelfde uitkomst als per-product, met begrensde queries."""

    def test_bulk_gelijk_aan_per_product(self) -> None:
        # Mix: ongecorrigeerd, gecorrigeerd-met-beweging, gecorrigeerd-zelfde-dag.
        p_ongecorr = self._product("Ongecorrigeerd")
        self._stock(p_ongecorr, 12, date(2026, 6, 10))

        p_gecorr = self._product("Gecorrigeerd")
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=p_gecorr,
            correction_date=date(2026, 6, 20),
            gecorrigeerde_stand=8,
            actor=self.user,
        )
        self._stock(p_gecorr, 5, date(2026, 6, 25))  # beweging na het ijkpunt

        bulk = bulk_nu_stand(self.tenant, self.OP_DATUM)
        for product in (p_ongecorr, p_gecorr):
            self.assertEqual(
                bulk[product.id],
                geschatte_stand_op(self.tenant, product, self.OP_DATUM),
                msg=f"bulk wijkt af van per-product voor {product.name}",
            )
        self.assertEqual(bulk[p_ongecorr.id], 12)
        self.assertEqual(bulk[p_gecorr.id], 13)  # ijkpunt 8 + 5 bijgebakken

    def test_query_count_schaalt_niet_met_aantal_producten(self) -> None:
        # Drie producten, allemaal gecorrigeerd op dezelfde teldag: 1 saldo-groep.
        teldag = date(2026, 6, 20)
        for i in range(3):
            p = self._product(f"Bulk{i}")
            boek_voorraad_correctie(
                tenant=self.tenant,
                product=p,
                correction_date=teldag,
                gecorrigeerde_stand=10,
                actor=self.user,
            )
            self._stock(p, 2, date(2026, 6, 25))
        # Vaste, kleine query-count: product-ids + correcties + 1 saldo-groep (2).
        with self.assertNumQueries(4):
            bulk_nu_stand(self.tenant, self.OP_DATUM)

    def test_bulk_tenant_isolatie(self) -> None:
        mijn = self._product("Mijn")
        self._stock(mijn, 7, date(2026, 6, 10))
        ander = self._product("Ander", tenant=self.other_tenant)
        self._stock(ander, 99, date(2026, 6, 10), tenant=self.other_tenant)
        bulk = bulk_nu_stand(self.tenant, self.OP_DATUM)
        self.assertEqual(bulk.get(mijn.id), 7)
        self.assertNotIn(ander.id, bulk)


class VoorraadDelenTests(_BulkBase):
    """De gedeelde telkern: twee helften, met de statussen en de horizon als knoppen."""

    def test_delen_splitsen_inleg_en_claims(self) -> None:
        product = self._product("Kokosmakronen")
        self._stock(product, 12, date(2026, 6, 10))
        self._verkoop(product, 4, date(2026, 6, 12))

        delen = bulk_voorraad_delen(self.tenant, {product.id: [product.id]}, self.OP_DATUM)
        self.assertEqual(delen[product.id].beschikbaar_gemaakt, 12)
        self.assertEqual(delen[product.id].geclaimd, 4)

    def test_horizon_haalt_toekomstige_claims_binnen(self) -> None:
        # De matrix stopt op vandaag; de muur telt door. Zelfde kern, andere knop.
        product = self._product("Kokosmakronen")
        self._stock(product, 12, date(2026, 6, 10))
        self._verkoop(product, 4, self.OP_DATUM + timedelta(days=7))

        tot_vandaag = bulk_voorraad_delen(self.tenant, {product.id: [product.id]}, self.OP_DATUM)
        self.assertEqual(tot_vandaag[product.id].geclaimd, 0)

        met_toekomst = bulk_voorraad_delen(
            self.tenant, {product.id: [product.id]}, self.OP_DATUM, tot=date(9999, 12, 31)
        )
        self.assertEqual(met_toekomst[product.id].geclaimd, 4)

    def test_statussen_zijn_een_parameter(self) -> None:
        product = self._product("Kokosmakronen")
        self._stock(product, 12, date(2026, 6, 10))
        self._verkoop(product, 4, date(2026, 6, 12), status="pending")

        revenue = bulk_voorraad_delen(self.tenant, {product.id: [product.id]}, self.OP_DATUM)
        self.assertEqual(revenue[product.id].geclaimd, 0)

        countable = bulk_voorraad_delen(
            self.tenant, {product.id: [product.id]}, self.OP_DATUM, statuses=COUNTABLE_STATUSES
        )
        self.assertEqual(countable[product.id].geclaimd, 4)

    def test_ankert_op_de_laatste_telling(self) -> None:
        product = self._product("Kokosmakronen")
        self._stock(product, 12, date(2026, 6, 10))
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=product,
            correction_date=date(2026, 6, 20),
            gecorrigeerde_stand=8,
            actor=self.user,
        )
        self._stock(product, 5, date(2026, 6, 25))

        delen = bulk_voorraad_delen(self.tenant, {product.id: [product.id]}, self.OP_DATUM)
        self.assertEqual(delen[product.id].beschikbaar_gemaakt, 13)  # ijkpunt 8 + 5
        self.assertEqual(delen[product.id].geclaimd, 0)
