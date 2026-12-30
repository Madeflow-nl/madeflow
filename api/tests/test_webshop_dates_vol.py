"""Datumcheck kent volle dagen voor dit mandje; eigen deeg telt niet tegen jezelf.

Zie ``docs/features/uitverkocht-duidelijk.md``. De rekenregels zelf (en de
gelijkheid met de muur) staan in ``orders/tests_services_passende_dag.py``.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.test import APIClient

from api.serializers.webshop_dates import MAX_MANDJE_REGELS, ProductsQuerySerializer
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from products.models import DoughPool, DoughPoolMember, Product, ProductPrice, VatCategory
from products.services.dough_hold import HOLDER_SESSION_KEY, hold_dough

SHOP_DOMAIN = "testbakkerij.nl"
EIGEN_HOLDER = "c0ffee00c0ffee00c0ffee00c0ffee00"


class _Basis(FrozenTimeMixin, MadeFlowTestCase):
    FIXED_NOW = datetime(2026, 5, 6, 9, 0, 0)  # woensdag

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True, open_days=[]
        )
        self.api = APIClient()

    def _product(self, naam: str, **velden: Any) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag, **velden
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("5.00")
        )
        return product

    def _order(self, product: Product, aantal: int, dag: date) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=dag,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("5.00"),
            total_price=Decimal("0.00"),
        )

    def _config(self, **params: str) -> Response:
        return self.api.get("/api/checkout-config/", params, HTTP_HOST=SHOP_DOMAIN)

    def _dates(self, **params: str) -> Response:
        return self.api.get("/api/available-dates/", params, HTTP_HOST=SHOP_DOMAIN)


@override_settings(ALLOWED_HOSTS=["*"])
class VolVoorMandjeTests(_Basis):
    def setUp(self) -> None:
        super().setUp()
        self.brood = self._product("Desembrood", daily_capacity=2)
        self.open_dagen = [
            date.fromisoformat(d["date"]) for d in self._config().data["available_dates"]
        ]

    def test_volle_dag_en_voorstel_dag(self) -> None:
        eerste, tweede = self.open_dagen[0], self.open_dagen[1]
        self._order(self.brood, 1, eerste)
        mandje = {"products": str(self.brood.pk), "aantallen": f"{self.brood.pk}:2"}
        for resp in (self._config(**mandje), self._dates(**mandje)):
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.data["vol_voor_mandje"], [eerste.isoformat()])
            self.assertEqual(resp.data["voorstel_dag"], tweede.isoformat())

    def test_met_dag_ook_de_problemen_van_die_dag(self) -> None:
        """Zelfde vorm als de weigering bij het plaatsen, zodat de kaart er een is."""
        eerste = self.open_dagen[0]
        self._order(self.brood, 1, eerste)
        resp = self._dates(
            products=str(self.brood.pk), aantallen=f"{self.brood.pk}:2", date=eerste.isoformat()
        )
        self.assertEqual(
            resp.data["capacity_problems"],
            [
                {
                    "soort": "deels",
                    "producten": [{"id": self.brood.pk, "naam": "Desembrood"}],
                    "dag": eerste.isoformat(),
                    "nog": 1,
                    "gevraagd": 2,
                }
            ],
        )
        tweede = self.open_dagen[1].isoformat()
        resp = self._config(aantallen=f"{self.brood.pk}:2", date=tweede)
        self.assertEqual(resp.data["capacity_problems"], [])

    def test_zonder_dag_geen_problemen_veld(self) -> None:
        resp = self._config(aantallen=f"{self.brood.pk}:2")
        self.assertNotIn("capacity_problems", resp.data)

    def test_zonder_aantallen_blijft_de_respons_zoals_hij_was(self) -> None:
        resp = self._config(products=str(self.brood.pk))
        self.assertNotIn("vol_voor_mandje", resp.data)
        self.assertNotIn("voorstel_dag", resp.data)
        self.assertIsInstance(self._dates().data, list)

    def test_te_groot_mandje_werkt_zonder_vol_check(self) -> None:
        """Geen 400 (de checkout moet blijven werken) en geen cap-toetsen."""
        paren = ",".join(f"{i}:1" for i in range(1, MAX_MANDJE_REGELS + 2))
        for haal in (self._config, self._dates):
            with CaptureQueriesContext(connection) as queries:
                resp = haal(aantallen=paren)
            self.assertEqual(resp.status_code, 200)
            self.assertNotIn("vol_voor_mandje", resp.data)
            self.assertFalse(any("orders_orderline" in q["sql"] for q in queries))

    def test_voorstel_houdt_rekening_met_de_besteltermijn_van_het_product(self) -> None:
        """De kaart stuurt alleen aantallen; ook dan telt de termijn per product."""
        eerste = self.open_dagen[0]
        self.brood.min_order_cutoff_days = (self.open_dagen[1] - date(2026, 5, 6)).days
        self.brood.save(update_fields=["min_order_cutoff_days"])
        resp = self._dates(aantallen=f"{self.brood.pk}:1", date=eerste.isoformat())
        self.assertNotIn(eerste.isoformat(), [d["date"] for d in resp.data["available_dates"]])
        self.assertNotEqual(resp.data["voorstel_dag"], eerste.isoformat())

    def test_product_van_andere_tenant_maakt_niets_vol(self) -> None:
        ander = Tenant.objects.create(name="Andere bakker", slug="andere-dates-vol")
        vreemd = Product.objects.create(
            tenant=ander,
            name="Vreemd",
            is_active=True,
            daily_capacity=0,
            vat_category=VatCategory.objects.create(
                tenant=ander, name="Laag", slug="laag-dv", rate=Decimal("9")
            ),
        )
        resp = self._config(aantallen=f"{vreemd.pk}:5")
        self.assertEqual(resp.data["vol_voor_mandje"], [])
        self.assertNotIn("Vreemd", resp.content.decode())

    def test_query_budget_vijf_producten_veertien_dagen(self) -> None:
        """Gemeten (10 okt 2026): zie BUDGET; per dag een volle cap-toets."""
        producten = [self.brood] + [
            self._product(f"Brood {i}", daily_capacity=10) for i in range(4)
        ]
        aantallen = ",".join(f"{p.pk}:1" for p in producten)
        ids = ",".join(str(p.pk) for p in producten)
        with CaptureQueriesContext(connection) as zonder:
            self._config(products=ids)
        with CaptureQueriesContext(connection) as met:
            resp = self._config(products=ids, aantallen=aantallen)
        self.assertEqual(len(resp.data["vol_voor_mandje"]), 0)
        self.assertLessEqual(len(met) - len(zonder), BUDGET)


BUDGET = 360


class MandjeRegelsSerializerTests(MadeFlowTestCase):
    def _regels(self, aantallen: str) -> list[tuple[int, int]]:
        serializer = ProductsQuerySerializer(data={"aantallen": aantallen})
        serializer.is_valid(raise_exception=True)
        return serializer.mandje_regels()

    def test_paren_worden_regels_en_onzin_valt_weg(self) -> None:
        self.assertEqual(self._regels("12:2, 15:1,abc,7:0,8:,:3,9:x"), [(12, 2), (15, 1)])

    def test_superscript_cijfer_valt_stil_weg(self) -> None:
        """isdigit laat "²" door en int() niet: dat was een 500."""
        self.assertEqual(self._regels("1:\u00b2,\u00b2:1,3:1"), [(3, 1)])
        serializer = ProductsQuerySerializer(data={"products": "\u00b2,4"})
        serializer.is_valid(raise_exception=True)
        self.assertEqual(serializer.cart_product_ids(), [4])

    def test_leeg_is_geen_regels(self) -> None:
        self.assertEqual(self._regels(""), [])

    def test_boven_de_grens_geen_regels(self) -> None:
        paren = ",".join(f"{i}:1" for i in range(1, MAX_MANDJE_REGELS + 2))
        self.assertEqual(self._regels(paren), [])
        precies = ",".join(f"{i}:1" for i in range(1, MAX_MANDJE_REGELS + 1))
        self.assertEqual(len(self._regels(precies)), MAX_MANDJE_REGELS)

    def test_zonder_products_gelden_de_ids_uit_aantallen(self) -> None:
        serializer = ProductsQuerySerializer(data={"aantallen": "12:2,15:1,12:1"})
        serializer.is_valid(raise_exception=True)
        self.assertEqual(serializer.cart_product_ids(), [12, 15])
        serializer = ProductsQuerySerializer(data={"products": "7", "aantallen": "12:2"})
        serializer.is_valid(raise_exception=True)
        self.assertEqual(serializer.cart_product_ids(), [7])


def _bakschema() -> dict[str, object]:
    """Elke dag een bak van 10 kg voor die dag zelf."""
    return {str(i): {"bakes": True, "kilos": "10.000", "serves": [i]} for i in range(1, 8)}


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class EigenDeegTeltNietTegenJezelfTests(_Basis):
    """Holds staan onder ``holder_id``; de teller moet die sleutel ook gebruiken."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_bakschema()
        )
        self.brood = self._product("Desembrood")
        DoughPoolMember.objects.create(
            pool=pool, product=self.brood, tenant=self.tenant, manual_dough_grams=Decimal("1000")
        )
        self.dag = date(2026, 5, 9)
        hold_dough(self.tenant, pool.pk, self.dag, EIGEN_HOLDER, Decimal("5000"))

    def _als_eigenaar_van_de_hold(self) -> None:
        sessie = self.api.session
        sessie[HOLDER_SESSION_KEY] = EIGEN_HOLDER
        sessie.save()

    def _catalogus_teller(self) -> int:
        resp = self.api.get("/api/products/", {"date": self.dag.isoformat()}, HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(EIGEN_HOLDER, resp.content.decode())
        brood = next(p for p in resp.json() if p["id"] == self.brood.pk)
        return int(brood["availability"]["available"])

    def _mandje_teller(self) -> int:
        resp = self._config(products=str(self.brood.pk), date=self.dag.isoformat())
        self.assertNotIn(EIGEN_HOLDER, resp.content.decode())
        return int(resp.data["cart_capacity"]["products"][0]["available"])

    def test_andermans_hold_verlaagt_de_teller(self) -> None:
        self.assertEqual(self._catalogus_teller(), 5)
        self.assertEqual(self._mandje_teller(), 5)

    def test_pot_probleem_noemt_geen_pot_of_kilos(self) -> None:
        tweede = self._product("Pistolet")
        DoughPoolMember.objects.create(
            pool=DoughPool.objects.get(tenant=self.tenant),
            product=tweede,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000"),
        )
        resp = self._config(aantallen=f"{self.brood.pk}:6,{tweede.pk}:6", date=self.dag.isoformat())
        [probleem] = resp.data["capacity_problems"]
        self.assertEqual(probleem["soort"], "samen")
        tekst = resp.content.decode()
        for verboden in ("Wit basisdeeg", "deeg", "kg", "kilo", "pool"):
            self.assertNotIn(verboden, tekst.split('"capacity_problems"')[1])

    def test_eigen_hold_verlaagt_de_eigen_teller_niet(self) -> None:
        self._als_eigenaar_van_de_hold()
        self.assertEqual(self._catalogus_teller(), 10)
        self.assertEqual(self._mandje_teller(), 10)
