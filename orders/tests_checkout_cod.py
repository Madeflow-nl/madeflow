"""Tests for cash-on-delivery (cod) checkout flow."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory, Product, ProductPrice, VatCategory


@override_settings(ROOT_URLCONF="shop.urls")
@patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CodCheckoutFlowTests(TestCase):
    """Tests for cash-on-delivery checkout flow."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            slug="retail", defaults={"name": "Retail", "tenant": self.tenant}
        )
        self.retail.allowed_payment_methods = ["mollie", "cod"]
        self.retail.save(update_fields=["allowed_payment_methods"])

        self.vat_laag, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.0900")}
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Zuurdesem",
            sku="ZD-COD-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("6.50")
        )
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan Klant",
            email="jan@test.nl",
            phone="0612345678",
        )

    def _order_payload(self, **overrides: Any) -> dict[str, Any]:
        """Standaard pickup order payload met cod."""
        data: dict[str, Any] = {
            "customer_name": "Jan Klant",
            "customer_email": "jan@test.nl",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": "2026-03-15",
            "pickup_location_id": self.location.pk,
            "turnstile_token": "test",
            "notes": "",
        }
        data.update(overrides)
        return data

    def test_cod_order_skips_mollie(self, _mock_turnstile: Any, _mock_date: Any) -> None:
        """cod order returns confirmation data, not Mollie URL."""
        api = APIClient()
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertNotIn("checkout_url", data)
        self.assertIn("order_number", data)
        self.assertIn("tracking_token", data)

    def test_cod_order_status_processing(self, _mock_turnstile: Any, _mock_date: Any) -> None:
        """cod order gets status processing immediately."""
        api = APIClient()
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.status, "processing")

    def test_cod_order_payment_method_saved(self, _mock_turnstile: Any, _mock_date: Any) -> None:
        """cod order has payment_method=cod."""
        api = APIClient()
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertEqual(order.payment_method, "cod")

    @patch("orders.services._order_confirmation_email.enqueue_order_confirmation")
    def test_cod_order_confirmation_email_sent(
        self, mock_enqueue: Any, _mock_turnstile: Any, _mock_date: Any
    ) -> None:
        """cod order enqueues confirmation email (via de queue sinds C7a)."""
        api = APIClient()
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertEqual(response.status_code, 201)
        mock_enqueue.assert_called_once()

    def test_cod_order_in_inbox(self, _mock_turnstile: Any, _mock_date: Any) -> None:
        """cod order appears in inbox (is_seen=False)."""
        api = APIClient()
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        self.assertFalse(order.is_seen)

    def test_cod_rejected_for_delivery_only(self, _mock_turnstile: Any, _mock_date: Any) -> None:
        """cod not available when fulfilment is delivery_only."""
        self.retail.fulfilment_mode = "delivery_only"
        self.retail.save(update_fields=["fulfilment_mode"])

        api = APIClient()
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertEqual(response.status_code, 400)

    def test_cod_confirmation_page_shows_pickup_info(
        self, _mock_turnstile: Any, _mock_date: Any
    ) -> None:
        """Confirmation page shows pickup payment info for cod orders."""
        api = APIClient()
        response = api.post("/api/orders/", self._order_payload(), format="json")
        self.assertEqual(response.status_code, 201)
        token = response.json()["tracking_token"]

        page = self.client.get(
            f"/bevestiging/{token}/",
            HTTP_HOST=self.tenant.domain or "testserver",
        )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Betaal bij afhalen")
