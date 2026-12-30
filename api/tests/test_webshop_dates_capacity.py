"""Cap-restant per mandje-product in de date-endpoints.

De zakelijke klant moet de grens zien tijdens het bestellen, niet pas bij het
afrekenen. Daarvoor geven ``available_dates`` en ``checkout_config`` bij een
gekozen datum het restant per mandje-product terug, uit dezelfde motor die de
catalogus-badge voedt. De harde muur bij het indienen blijft het vangnet.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from django.test import override_settings
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product, ProductPrice

SHOP_DOMAIN = "testbakkerij.nl"


@override_settings(ALLOWED_HOSTS=["*"])
class CartCapacityTests(FrozenTimeMixin, MadeFlowTestCase):
    """``?products=..&date=..`` geeft per product hoeveel er die dag nog bij kan."""

    FIXED_NOW = datetime(2026, 5, 6, 9, 0, 0)  # woensdag

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True, open_days=[]
        )
        self.api = APIClient()
        self.day = self.FIXED_NOW.date() + timedelta(days=3)

        self.brood = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DES-CART",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=10,
        )
        ProductPrice.objects.create(
            product=self.brood, category=self.price_category, price=Decimal("5.00")
        )
        self.vrij = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CRO-CART",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.vrij, category=self.price_category, price=Decimal("2.00")
        )

    def _dates(self, **params: str) -> Response:
        return self.api.get("/api/available-dates/", params, HTTP_HOST=SHOP_DOMAIN)

    def _config(self, **params: str) -> Response:
        return self.api.get("/api/checkout-config/", params, HTTP_HOST=SHOP_DOMAIN)

    def _order(self, qty: int, day: date) -> None:
        other = Customer.objects.create(
            tenant=self.tenant,
            name=f"Ander {qty}-{day}",
            email=f"a{qty}{day}@example.com",
            price_category=self.price_category,
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=other,
            pickup_date=day,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.brood,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
            total_tax=Decimal("0.45") * qty,
            tax_rate=Decimal("0.0900"),
        )

    def test_restant_reflects_what_others_already_ordered(self) -> None:
        """Cap 10, 7 al besteld: het endpoint meldt 3 over."""
        self._order(7, self.day)

        resp = self._dates(products=str(self.brood.pk), date=self.day.isoformat())

        self.assertEqual(resp.status_code, 200)
        payload = resp.data["cart_capacity"]
        self.assertEqual(payload["date"], self.day.isoformat())
        row = payload["products"][0]
        self.assertEqual(row["product_id"], self.brood.pk)
        self.assertEqual(row["name"], "Desembrood")
        self.assertEqual(row["available"], 3)
        self.assertEqual(row["capacity"], 10)
        self.assertFalse(row["sold_out"])

    def test_full_day_is_reported_as_sold_out(self) -> None:
        """Cap vol: restant 0 en de uitverkocht-vlag staat."""
        self._order(10, self.day)

        resp = self._dates(products=str(self.brood.pk), date=self.day.isoformat())

        row = resp.data["cart_capacity"]["products"][0]
        self.assertEqual(row["available"], 0)
        self.assertTrue(row["sold_out"])

    def test_the_restant_is_per_date(self) -> None:
        """Een andere dag heeft zijn eigen telling; drukte verhuist niet mee."""
        self._order(10, self.day)
        andere_dag = self.day + timedelta(days=1)

        resp = self._dates(products=str(self.brood.pk), date=andere_dag.isoformat())

        self.assertEqual(resp.data["cart_capacity"]["products"][0]["available"], 10)

    def test_product_without_a_cap_is_left_out(self) -> None:
        """Onbeperkt is geen getal: zo'n product hoort niet in de lijst."""
        resp = self._dates(products=f"{self.brood.pk},{self.vrij.pk}", date=self.day.isoformat())

        ids = [row["product_id"] for row in resp.data["cart_capacity"]["products"]]
        self.assertEqual(ids, [self.brood.pk])

    def test_without_a_date_there_is_no_restant(self) -> None:
        """Zonder datum is "hoeveel kan er nog" niet te beantwoorden."""
        resp = self._dates(products=str(self.brood.pk))

        self.assertNotIn("cart_capacity", resp.data)

    def test_without_products_the_response_is_unchanged(self) -> None:
        """Additief: een kale aanroep blijft de platte lijst van vroeger."""
        resp = self._dates()

        self.assertIsInstance(resp.data, list)

    def test_checkout_config_reports_the_same_restant(self) -> None:
        """Beide endpoints delen de helper, dus ze geven hetzelfde getal."""
        self._order(7, self.day)

        resp = self._config(products=str(self.brood.pk), date=self.day.isoformat())

        self.assertEqual(resp.data["cart_capacity"]["products"][0]["available"], 3)

    def test_an_unreadable_date_is_a_clean_400(self) -> None:
        """Onleesbare datum = fout aan de voordeur, geen stille lege respons."""
        resp = self._dates(products=str(self.brood.pk), date="gisteren")

        self.assertEqual(resp.status_code, 400)

    def test_a_foreign_product_id_is_ignored(self) -> None:
        """Product van een andere tenant lekt niet en geeft geen 500."""
        from core.models import Tenant

        other_tenant = Tenant.objects.create(name="Andere Bakker", slug="andere-bakker")
        foreign = Product.objects.create(
            tenant=other_tenant,
            name="Vreemd brood",
            sku="VRB-001",
            is_active=True,
            daily_capacity=5,
        )

        resp = self._dates(products=f"{self.brood.pk},{foreign.pk}", date=self.day.isoformat())

        self.assertEqual(resp.status_code, 200)
        ids = [row["product_id"] for row in resp.data["cart_capacity"]["products"]]
        self.assertEqual(ids, [self.brood.pk])
