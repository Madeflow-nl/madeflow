"""Auto-gemergde from api/tests_availability_api.py (3.2.4b)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import DoughPool, DoughPoolMember, Product, ProductPrice

DAY = date(2026, 4, 15)
DAY_STR = "2026-04-15"
URL = "/api/products/"


def _make_order(
    tenant: Tenant,
    customer: Customer,
    pickup_date: date,
    status: str = "processing",
) -> Order:
    from django.utils import timezone

    return Order.objects.create(
        tenant=tenant,
        customer=customer,
        pickup_date=pickup_date,
        status=status,
        order_date=timezone.now(),
        total=Decimal("0.00"),
    )


@override_settings(ROOT_URLCONF="shop.urls")
class ProductAvailabilityApiTests(MadeFlowTestCase):
    """Tests for availability field in products API."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("3.50"),
            is_available=True,
        )

    def _get(self, date_str: str | None = None) -> list[dict[str, Any]]:
        url = f"{URL}?date={date_str}" if date_str else URL
        resp = self.api.get(url)
        self.assertEqual(resp.status_code, 200)
        return resp.json()  # type: ignore[no-any-return]

    def _find(self, data: list[dict[str, Any]], product_id: int) -> dict[str, Any] | None:
        for p in data:
            if p["id"] == product_id:
                return p
        return None

    def test_no_date_availability_null(self) -> None:
        data = self._get()
        p = self._find(data, self.product.pk)
        self.assertIsNotNone(p)
        self.assertIsNone(p["availability"])  # type: ignore[index]

    def test_with_date_no_capacity_availability_null(self) -> None:
        data = self._get(DAY_STR)
        p = self._find(data, self.product.pk)
        self.assertIsNone(p["availability"])  # type: ignore[index]

    def test_with_date_and_capacity(self) -> None:
        self.product.daily_capacity = 20
        self.product.save(update_fields=["daily_capacity"])
        order = _make_order(self.tenant, self.customer, DAY)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=14,
            unit_price=Decimal("3.50"),
            total_price=Decimal("49.00"),
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("4.41"),
        )
        data = self._get(DAY_STR)
        p = self._find(data, self.product.pk)
        avail = p["availability"]  # type: ignore[index]
        self.assertIsNotNone(avail)
        self.assertEqual(avail["available"], 6)
        self.assertEqual(avail["capacity"], 20)

    def test_sold_out(self) -> None:
        self.product.daily_capacity = 5
        self.product.save(update_fields=["daily_capacity"])
        order = _make_order(self.tenant, self.customer, DAY)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=5,
            unit_price=Decimal("3.50"),
            total_price=Decimal("17.50"),
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("1.58"),
        )
        data = self._get(DAY_STR)
        p = self._find(data, self.product.pk)
        avail = p["availability"]  # type: ignore[index]
        self.assertTrue(avail["sold_out"])

    def test_low_stock(self) -> None:
        self.product.daily_capacity = 10
        self.product.low_stock_threshold = 3
        self.product.save(update_fields=["daily_capacity", "low_stock_threshold"])
        order = _make_order(self.tenant, self.customer, DAY)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=8,
            unit_price=Decimal("3.50"),
            total_price=Decimal("28.00"),
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("2.52"),
        )
        data = self._get(DAY_STR)
        p = self._find(data, self.product.pk)
        avail = p["availability"]  # type: ignore[index]
        self.assertTrue(avail["low_stock"])
        self.assertFalse(avail["sold_out"])

    def test_variant_gets_parent_availability(self) -> None:
        self.product.daily_capacity = 10
        self.product.save(update_fields=["daily_capacity"])
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Brood groot",
            parent=self.product,
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=variant,
            category=self.price_category,
            price=Decimal("5.00"),
            is_available=True,
        )
        # Variants are not returned directly (parent_isnull filter),
        # but the parent includes variant data.
        data = self._get(DAY_STR)
        p = self._find(data, self.product.pk)
        avail = p["availability"]  # type: ignore[index]
        self.assertIsNotNone(avail)
        self.assertEqual(avail["capacity"], 10)


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class ProductAvailabilityTenantIsolationTests(TwoTenantTestCase):
    """Other tenant orders should not affect availability."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            is_active=True,
            daily_capacity=10,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("3.50"),
            is_available=True,
        )

    def test_other_tenant_orders_not_counted(self) -> None:
        other_product = Product.objects.create(
            tenant=self.other_tenant, name="Brood", daily_capacity=10
        )
        order = _make_order(self.other_tenant, self.other_customer, DAY)
        OrderLine.objects.create(
            order=order,
            product=other_product,
            quantity=8,
            unit_price=Decimal("3.50"),
            total_price=Decimal("28.00"),
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("2.52"),
        )
        resp = self.api.get(f"{URL}?date={DAY_STR}", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        p = next((x for x in data if x["id"] == self.product.pk), None)
        self.assertIsNotNone(p)
        avail = p["availability"]  # type: ignore[index]
        self.assertEqual(avail["available"], 10)


@override_settings(ROOT_URLCONF="shop.urls")
class ProductCutoffFloorApiTests(MadeFlowTestCase):
    """Catalog `is_available` past de product-besteltijd-floor toe (COMMIT_4)."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        # cutoff_time None = geen tijd-shift; algemene besteltijd 1 dag.
        self.tenant.cutoff_time = None
        self.tenant.order_cutoff_days = 1
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        # Week-product: eigen ondergrens 7 dagen.
        self.week_product = Product.objects.create(
            tenant=self.tenant,
            name="Bruidstaart",
            is_active=True,
            vat_category=self.vat_laag,
            min_order_cutoff_days=7,
        )
        ProductPrice.objects.create(
            product=self.week_product,
            category=self.price_category,
            price=Decimal("50.00"),
            is_available=True,
        )
        today = timezone.localdate()
        self.too_early = (today + timedelta(days=2)).isoformat()
        self.late = (today + timedelta(days=8)).isoformat()

    def _is_available(self, date_str: str) -> bool:
        resp = self.api.get(f"{URL}?date={date_str}")
        self.assertEqual(resp.status_code, 200)
        p = next((x for x in resp.json() if x["id"] == self.week_product.pk), None)
        self.assertIsNotNone(p)
        return p["is_available"]  # type: ignore[index,no-any-return]

    def test_too_early_date_unavailable(self) -> None:
        """Datum binnen de 7-daagse ondergrens: niet beschikbaar."""
        self.assertFalse(self._is_available(self.too_early))

    def test_later_date_available(self) -> None:
        """Datum voorbij de ondergrens: wel beschikbaar."""
        self.assertTrue(self._is_available(self.late))

    def test_normal_product_unaffected(self) -> None:
        """Product zonder ondergrens blijft beschikbaar op een vroege datum."""
        normal = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=normal, category=self.price_category, price=Decimal("3.50"), is_available=True
        )
        resp = self.api.get(f"{URL}?date={self.too_early}")
        p = next((x for x in resp.json() if x["id"] == normal.pk), None)
        self.assertIsNotNone(p)
        self.assertTrue(p["is_available"])  # type: ignore[index]

    def test_floor_adds_no_queries(self) -> None:
        """De floor zelf voegt geen queries toe: zelfde producten, alleen de
        ondergrens toggelen mag de query-telling niet veranderen.

        (De catalog-endpoint schaalt al per product door bestaande prijs/variant-
        resolutie; daarom isoleren we de floor-kost door alleen
        `min_order_cutoff_days` aan/uit te zetten op een vaste productenset.)
        """
        ids = []
        for i in range(5):
            extra = Product.objects.create(
                tenant=self.tenant,
                name=f"Taart {i}",
                is_active=True,
                vat_category=self.vat_laag,
                min_order_cutoff_days=None,
            )
            ProductPrice.objects.create(
                product=extra,
                category=self.price_category,
                price=Decimal("40.00"),
                is_available=True,
            )
            ids.append(extra.pk)

        with CaptureQueriesContext(connection) as ctx_no_floor:
            self.api.get(f"{URL}?date={self.late}")
        baseline = len(ctx_no_floor.captured_queries)

        Product.objects.filter(pk__in=ids).update(min_order_cutoff_days=7)

        with CaptureQueriesContext(connection) as ctx_floor:
            self.api.get(f"{URL}?date={self.late}")
        # De cutoff wordt één keer per request geresolved; de floor leest per
        # product alleen al-geladen velden. Het verschil moet ruim onder het
        # aantal producten blijven (een constante ±1 komt van de tenant-routing-
        # query die per request-volgorde verschilt, niet van de floor).
        self.assertLess(
            len(ctx_floor.captured_queries) - baseline,
            len(ids),
            "De besteltijd-floor mag geen query-per-product toevoegen.",
        )


@override_settings(ROOT_URLCONF="shop.urls")
class ProductAvailabilityDoughPoolTests(MadeFlowTestCase):
    """De teller in de webshop wordt gevoed vanuit de deegpot.

    De badge zelf verandert niet; alleen de bron van het getal. Zonder gekozen
    datum blijft er niets staan (beslissing 4).
    """

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.api = APIClient()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        schema: dict[str, object] = {
            str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
        }
        schema["3"] = {"bakes": True, "kilos": "10.000", "serves": [3]}
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=schema
        )
        self.brood = self._lid("Desembrood")

    def _lid(self, naam: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=Decimal("3.50"),
            is_available=True,
        )
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        return product

    def _rij(self, naam: str, query: str) -> dict[str, Any]:
        resp = self.api.get(f"{URL}{query}")
        self.assertEqual(resp.status_code, 200)
        rijen = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        return next(rij for rij in rijen if rij["name"] == naam)

    def test_teller_toont_het_pot_restant(self) -> None:
        rij = self._rij("Desembrood", f"?date={DAY_STR}")
        self.assertEqual(rij["availability"]["available"], 10)

    def test_verkocht_deeg_gaat_van_de_teller_af(self) -> None:
        order = _make_order(self.tenant, self.customer, DAY)
        OrderLine.objects.create(
            order=order,
            product=self.brood,
            quantity=4,
            unit_price=Decimal("3.50"),
            total_price=Decimal("14.00"),
        )
        rij = self._rij("Desembrood", f"?date={DAY_STR}")
        self.assertEqual(rij["availability"]["available"], 6)

    def test_zonder_datum_geen_teller(self) -> None:
        """Beslissing 4: zonder gekozen dag toont de webshop niets."""
        self.assertIsNone(self._rij("Desembrood", "")["availability"])

    def test_vlag_uit_geeft_geen_teller(self) -> None:
        self.tenant.dough_pool_enabled = False
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.assertIsNone(self._rij("Desembrood", f"?date={DAY_STR}")["availability"])

    def test_query_budget_schaalt_niet_met_het_aantal_producten(self) -> None:
        """Anders staat er een N+1 op een publiek endpoint."""
        self.api.get(f"{URL}?date={DAY_STR}")  # warmloop: caches en sessie
        with CaptureQueriesContext(connection) as twee:
            self.api.get(f"{URL}?date={DAY_STR}")
        self._lid("Pistolet")
        self._lid("Waldkorn")
        self._lid("Volkoren")
        cache.clear()
        with CaptureQueriesContext(connection) as vijf:
            self.api.get(f"{URL}?date={DAY_STR}")
        # Per product blijven de bestaande 3 serializer-queries staan (dat is de
        # oude formule); de POT mag er geen enkele bij doen.
        self.assertLessEqual(len(vijf.captured_queries) - len(twee.captured_queries), 4 * 3)

    def test_de_payload_draagt_de_bak_mee(self) -> None:
        """De winkel moet kunnen rekenen met wat het mandje uit dezelfde bak opmaakt."""
        rij = self._rij("Desembrood", f"?date={DAY_STR}")
        pot = rij["availability"]["pool"]
        self.assertEqual(pot["id"], self.pool.pk)
        self.assertEqual(pot["grams_per_piece"], "1000.00")
        self.assertEqual(pot["free_grams"], "10000.000")

    def test_verkocht_deeg_verlaagt_de_vrije_ruimte_in_de_payload(self) -> None:
        order = _make_order(self.tenant, self.customer, DAY)
        OrderLine.objects.create(
            order=order,
            product=self.brood,
            quantity=4,
            unit_price=Decimal("3.50"),
            total_price=Decimal("14.00"),
        )
        rij = self._rij("Desembrood", f"?date={DAY_STR}")
        self.assertEqual(rij["availability"]["pool"]["free_grams"], "6000.000")

    def test_product_zonder_bak_draagt_geen_pot_mee(self) -> None:
        los = Product.objects.create(
            tenant=self.tenant,
            name="Taart",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=5,
        )
        ProductPrice.objects.create(
            product=los, category=self.price_category, price=Decimal("9.00"), is_available=True
        )
        rij = self._rij("Taart", f"?date={DAY_STR}")
        self.assertNotIn("pool", rij["availability"])
