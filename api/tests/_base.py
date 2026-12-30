"""Gedeelde test base-classes voor api/tests/.

Geëxtraheerd uit ``api/tests_order_create.py`` en ``api/tests_product_api.py``
tijdens 3.2.4b zodat de scenario-files per cluster onder de 400-regel
budget passen. Geen logica-wijziging tov de originele bases.

- ``OrderCreateEndpointTestBase``: setUp met tenant/customer/products/prices/
  pickup_location en helpers ``_pickup_order_data`` /
  ``_delivery_order_data`` / ``_mollie_delivery_order_data`` /
  ``_counter_order_data``. ``@override_settings(RATELIMIT_ENABLE=False)`` op
  class-level zodat alle child-tests zonder rate-limit draaien.
- ``ProductAPITestBase``: setUp met authenticated client + tenant +
  staff-role + price/vat categories. ``BASE_URL`` + ``_url()`` helper
  voor URL-bouw in product-mgmt endpoints.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import PickupLocation
from products.models import PriceCategory, Product, ProductPrice, VatCategory


@override_settings(RATELIMIT_ENABLE=False)
class OrderCreateEndpointTestBase(TestCase):
    """Base test class with common setup."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)

        # Mollie-key zodat de buitendeur-guard de Mollie-tests doorlaat
        # (correct geconfigureerde tenant); tests die het ontbreken testen
        # halen 'm expliciet weg. Waarde is dummy: PaymentService wordt gemockt.
        self.tenant.mollie_api_key = "test_base_mollie_key"
        self.tenant.save(update_fields=["mollie_api_key"])

        # Bezorgbestellingen betalen online (betalen bij afhalen kan alleen bij afhalen),
        # dus de betaaldienst is standaard nagebootst. Een test die het gedrag van de
        # betaaldienst zelf toetst, zet er met @patch zijn eigen namaak overheen.
        betaaldienst = patch("orders.services.webshop_checkout.PaymentService")
        namaak = betaaldienst.start()
        self.addCleanup(betaaldienst.stop)
        namaak.return_value.create_payment.return_value = (
            MagicMock(),
            "https://mollie.example/checkout/basis",
        )

        # Customer
        self.existing_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Bestaande Klant",
            email="bestaand@example.com",
            phone="0612345678",
        )

        # VAT categories (from migrations)
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.vat_hoog = VatCategory.objects.get(slug="hoog", tenant=self.tenant)

        # Price category
        self.retail = PriceCategory.objects.get(slug="retail")
        self.retail.allowed_payment_methods = ["mollie", "cod", "on_account"]
        self.retail.save(update_fields=["allowed_payment_methods"])

        # Products
        self.product = Product.objects.create(
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
            tenant=self.tenant,
        )
        self.shipping_product = Product.objects.create(
            name="Verzendkosten",
            sku="SHIP001",
            is_active=True,
            vat_category=self.vat_hoog,
            is_shipping_fee=True,
            tenant=self.tenant,
        )

        # Prices
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("5.00")
        )
        ProductPrice.objects.create(
            product=self.shipping_product, category=self.retail, price=Decimal("6.95")
        )
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

    def _pickup_order_data(self) -> dict[str, Any]:
        """Valid pickup order data with a date guaranteed to be available."""
        future_date = (date.today() + timedelta(days=7)).isoformat()
        return {
            "customer_name": "Test Klant",
            "customer_email": "test@example.com",
            "customer_phone": "0698765432",
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": future_date,
            "pickup_location_id": self.location.pk,
            "notes": "Test notitie",
        }

    def _delivery_order_data(self) -> dict[str, Any]:
        """Valid delivery order data (online betaald; de betaaldienst is nagebootst)."""
        future_date = (date.today() + timedelta(days=7)).isoformat()
        return {
            "customer_name": "Bezorg Klant",
            "customer_email": "bezorg@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "fulfilment_type": "delivery",
            "payment_method": "mollie",
            "delivery_date": future_date,
            "shipping_name": "Jan Jansen",
            "shipping_address_1": "Hoofdstraat 1",
            "shipping_postcode": "1234AB",
            "shipping_city": "Amsterdam",
            "shipping_country": "NL",
        }

    def _mollie_delivery_order_data(self) -> dict[str, Any]:
        """Delivery order data with Mollie payment."""
        data = self._delivery_order_data()
        data["payment_method"] = "mollie"
        return data

    def _counter_order_data(self) -> dict[str, Any]:
        """Toonbankbestelling: de openbare webshop weigert dit besteltype."""
        return {
            "customer_name": "Balie Klant",
            "customer_email": "balie@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "fulfilment_type": "counter",
            "payment_method": "cod",
        }


BASE_URL = "/api/products/manage/"


def _url(pk: int | None = None, suffix: str = "") -> str:
    """Build a URL for the product management API."""
    if pk and suffix:
        return f"{BASE_URL}{pk}/{suffix}/"
    if pk:
        return f"{BASE_URL}{pk}/"
    return BASE_URL


class ProductAPITestBase(TestCase):
    """Base class with authenticated client and test data."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.retail_cat = PriceCategory.objects.get(slug="retail")
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
