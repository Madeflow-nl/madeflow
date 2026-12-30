"""checkout-config geeft cart_is_boeking mee (boekmodus van de afrekenpagina).

Zie docs/features/boeking-product.md. Alleen weergave: de server-validatie van
dag, capaciteit en prijs blijft ongewijzigd.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.test import APIClient

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from orders.tests_services_boeking import QUERIES_PER_DAG
from products.models import Product, ProductOption, ProductPrice

SHOP_DOMAIN = "testbakkerij.nl"


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutConfigBoekingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True, open_days=[]
        )
        self.api = APIClient()
        self.workshop = Product.objects.create(
            tenant=self.tenant,
            name="Workshop",
            is_active=True,
            is_boeking=True,
            vat_category=self.vat_laag,
            available_days=[7],
        )
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )

    def _config(self, **params: str) -> Response:
        return self.api.get("/api/checkout-config/", params, HTTP_HOST=SHOP_DOMAIN)

    def test_alleen_boeking_geeft_true(self) -> None:
        resp = self._config(products=str(self.workshop.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertIs(resp.json()["cart_is_boeking"], True)

    def test_geen_boeking_geeft_false(self) -> None:
        resp = self._config(products=str(self.brood.pk))
        self.assertIs(resp.json()["cart_is_boeking"], False)

    def test_gemengd_mandje_geeft_false(self) -> None:
        resp = self._config(products=f"{self.workshop.pk},{self.brood.pk}")
        self.assertIs(resp.json()["cart_is_boeking"], False)

    def test_zonder_mandje_geeft_false(self) -> None:
        self.assertIs(self._config().json()["cart_is_boeking"], False)

    def test_variant_erft_boeking_van_parent(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Workshop duo",
            is_active=True,
            vat_category=self.vat_laag,
            parent=self.workshop,
        )
        resp = self._config(products=str(variant.pk))
        self.assertIs(resp.json()["cart_is_boeking"], True)

    def test_boeking_van_andere_tenant_telt_niet(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-boekmodus")
        vreemd = Product.objects.create(
            tenant=other, name="Vreemde workshop", is_active=True, is_boeking=True
        )
        resp = self._config(products=str(vreemd.pk))
        self.assertIs(resp.json()["cart_is_boeking"], False)


#: Extra queries die de keuze 1 of 2 personen in boekmodus mag kosten (twee keer
#: ``bouw_boek_cart`` plus de optie-telling). Gemeten 8 op 27 okt 2026; hard plafond.
KEUZES_QUERY_PLAFOND = 8


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutConfigBoekingKeuzesTests(CheckoutConfigBoekingTests):
    """Boekmodus: checkout-config geeft de mandje-items voor 1 en 2 personen mee."""

    def setUp(self) -> None:
        super().setUp()
        ProductPrice.objects.create(
            product=self.workshop,
            category=self.price_category,
            price=Decimal("454.13"),
            is_available=True,
        )
        self.tweede = ProductOption.objects.create(
            product=self.workshop, name="Tweede persoon", price_adjustment=Decimal("229.36")
        )

    def test_boekmodus_geeft_twee_keuzes(self) -> None:
        keuzes = self._config(products=str(self.workshop.pk)).json()["boeking_keuzes"]
        self.assertEqual([k["selected_option_ids"] for k in keuzes], [[], [self.tweede.pk]])
        self.assertEqual([k["price"] for k in keuzes], ["495.00", "495.00"])
        self.assertEqual(keuzes[1]["options_total"], "250.00")

    def test_gewoon_mandje_geen_keuzes_en_geen_werk(self) -> None:
        with patch("api.views.webshop_dates.boeking_keuzes") as keuzes:
            data = self._config(products=str(self.brood.pk)).json()
        self.assertEqual(data["boeking_keuzes"], [])
        keuzes.assert_not_called()

    def test_zonder_mandje_geen_keuzes(self) -> None:
        self.assertEqual(self._config().json()["boeking_keuzes"], [])

    def test_andere_tenant_geen_keuzes(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-keuzes")
        vreemd = Product.objects.create(
            tenant=other, name="Vreemde workshop", is_active=True, is_boeking=True
        )
        ProductOption.objects.create(product=vreemd, name="Tweede persoon", price_adjustment=1)
        self.assertEqual(self._config(products=str(vreemd.pk)).json()["boeking_keuzes"], [])

    def test_query_plafond(self) -> None:
        with patch("api.views.webshop_dates.boeking_keuzes", return_value=[]):
            with CaptureQueriesContext(connection) as zonder:
                self._config(products=str(self.workshop.pk))
        with CaptureQueriesContext(connection) as met:
            self._config(products=str(self.workshop.pk))
        extra = len(met.captured_queries) - len(zonder.captured_queries)
        self.assertLessEqual(extra, KEUZES_QUERY_PLAFOND)


@override_settings(ALLOWED_HOSTS=["*"], RATELIMIT_ENABLE=False)
class CheckoutConfigVolleBoekingsdagenTests(FrozenTimeMixin, MadeFlowTestCase):
    """Boekmodus: een volle zondag staat vooraf als "Volgeboekt" (``vol: true``)."""

    FIXED_NOW = datetime(2026, 5, 6, 9, 0, 0)  # woensdag
    VOL = date(2026, 5, 10)  # zondag
    VRIJ = date(2026, 5, 17)  # zondag

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True, open_days=[]
        )
        self.api = APIClient()
        self.workshop = Product.objects.create(
            tenant=self.tenant,
            name="Workshop",
            is_active=True,
            is_boeking=True,
            vat_category=self.vat_laag,
            available_days=[7],
            daily_capacity=1,
        )
        self.brood = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            is_active=True,
            vat_category=self.vat_laag,
            available_days=[7],
            daily_capacity=1,
        )

    def _config(self, **params: str) -> dict[str, Any]:
        resp = self.api.get("/api/checkout-config/", params, HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        data: dict[str, Any] = resp.json()
        return data

    def _boek(self, product: Product, dag: date) -> None:
        klant = Customer.objects.create(tenant=self.tenant, name="Niels", email="n@example.com")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=klant,
            pickup_date=dag,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("95.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("95.00"),
            total_price=Decimal("95.00"),
            total_tax=Decimal("7.84"),
            tax_rate=Decimal("0.0900"),
        )

    @staticmethod
    def _beschikbaar(data: dict[str, Any]) -> set[str]:
        return {d["date"] for d in data["available_dates"]}

    @staticmethod
    def _gesloten(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {d["date"]: d for d in data["closed_dates"]}

    def test_volle_zondag_is_volgeboekt_en_niet_te_kiezen(self) -> None:
        self._boek(self.workshop, self.VOL)
        data = self._config(products=str(self.workshop.pk))
        self.assertNotIn(self.VOL.isoformat(), self._beschikbaar(data))
        self.assertEqual(
            self._gesloten(data)[self.VOL.isoformat()],
            {"date": self.VOL.isoformat(), "reason": "Volgeboekt", "vol": True},
        )

    def test_vrije_zondag_blijft_beschikbaar(self) -> None:
        self._boek(self.workshop, self.VOL)
        data = self._config(products=str(self.workshop.pk))
        self.assertIn(self.VRIJ.isoformat(), self._beschikbaar(data))
        self.assertNotIn(self.VRIJ.isoformat(), self._gesloten(data))

    def test_zonder_boekingen_geen_volle_dagen(self) -> None:
        data = self._config(products=str(self.workshop.pk))
        self.assertIn(self.VOL.isoformat(), self._beschikbaar(data))
        self.assertFalse(any(d.get("vol") for d in data["closed_dates"]))

    @patch("api.views.webshop_dates.volle_boekingsdagen")
    def test_gewoon_mandje_rekent_geen_volle_dagen(self, volle: MagicMock) -> None:
        self._boek(self.brood, self.VOL)
        data = self._config(products=str(self.brood.pk))
        volle.assert_not_called()
        # Gedrag zoals voorheen: de broodmelding volgt pas na het kiezen van de dag.
        self.assertIn(self.VOL.isoformat(), self._beschikbaar(data))
        self.assertNotIn(self.VOL.isoformat(), self._gesloten(data))

    @patch("api.views.webshop_dates.volle_boekingsdagen")
    def test_gemengd_mandje_rekent_geen_volle_dagen(self, volle: MagicMock) -> None:
        self._config(products=f"{self.workshop.pk},{self.brood.pk}")
        volle.assert_not_called()

    def test_product_van_andere_tenant_geeft_geen_boekmodus(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-volle-dag")
        vreemd = Product.objects.create(
            tenant=other,
            name="Vreemde workshop",
            is_active=True,
            is_boeking=True,
            daily_capacity=1,
        )
        data = self._config(products=str(vreemd.pk))
        self.assertIs(data["cart_is_boeking"], False)
        self.assertFalse(any(d.get("vol") for d in data["closed_dates"]))

    def test_query_plafond_per_kandidaat_dag(self) -> None:
        with patch("api.views.webshop_dates.volle_boekingsdagen", return_value=set()):
            with CaptureQueriesContext(connection) as zonder:
                data = self._config(products=str(self.workshop.pk))
        kandidaten = len(data["available_dates"])
        self.assertGreater(kandidaten, 0)
        with CaptureQueriesContext(connection) as met:
            self._config(products=str(self.workshop.pk))
        extra = len(met.captured_queries) - len(zonder.captured_queries)
        self.assertLessEqual(extra, QUERIES_PER_DAG * kandidaten)


class ProductBoekingEffectiefTests(MadeFlowTestCase):
    def test_eigen_vlag(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="W", is_boeking=True)
        self.assertTrue(product.boeking_effectief)

    def test_variant_volgt_parent(self) -> None:
        parent = Product.objects.create(tenant=self.tenant, name="W", is_boeking=True)
        variant = Product.objects.create(tenant=self.tenant, name="W2", parent=parent)
        self.assertTrue(variant.boeking_effectief)

    def test_gewoon_product(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="Brood")
        self.assertFalse(product.boeking_effectief)
