"""Tests for order create idempotency key."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory, Product, ProductPrice, VatCategory


@override_settings(TURNSTILE_ENABLED=False)
class TestOrderIdempotency(TestCase):
    """Test idempotency key prevents duplicate orders."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.vat, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.09")}
        )
        self.category, _ = PriceCategory.objects.get_or_create(
            slug="retail", tenant=self.tenant, defaults={"name": "Retail"}
        )
        self.category.allowed_payment_methods = ["mollie", "cod", "on_account"]
        self.category.save(update_fields=["allowed_payment_methods"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat
        )
        ProductPrice.objects.create(
            product=self.product, category=self.category, price=Decimal("3.50")
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )
        self.client = APIClient()

    def _order_payload(self, **overrides: Any) -> dict[str, Any]:
        """Base order payload."""
        payload = {
            "customer_name": "Test Klant",
            "customer_email": "test@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": (date.today() + timedelta(days=2)).isoformat(),
            "pickup_location_id": self.location.pk,
        }
        payload.update(overrides)
        return payload

    def test_duplicate_key_returns_existing_order(self) -> None:
        """Second POST with same key returns 200 with existing order."""
        key = str(uuid.uuid4())
        payload = self._order_payload(idempotency_key=key)

        resp1 = self.client.post("/api/orders/", payload, format="json")
        self.assertEqual(resp1.status_code, 201)

        resp2 = self.client.post("/api/orders/", payload, format="json")
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp1.json()["order_number"], resp2.json()["order_number"])
        self.assertEqual(Order.objects.filter(idempotency_key=key).count(), 1)

    def test_different_keys_create_separate_orders(self) -> None:
        """Different keys create different orders."""
        payload1 = self._order_payload(idempotency_key=str(uuid.uuid4()))
        payload2 = self._order_payload(idempotency_key=str(uuid.uuid4()))

        resp1 = self.client.post("/api/orders/", payload1, format="json")
        resp2 = self.client.post("/api/orders/", payload2, format="json")

        self.assertEqual(resp1.status_code, 201)
        self.assertEqual(resp2.status_code, 201)
        self.assertNotEqual(resp1.json()["order_number"], resp2.json()["order_number"])

    def test_no_key_always_creates(self) -> None:
        """Without key, every POST creates a new order (backwards compatible)."""
        payload = self._order_payload()

        resp1 = self.client.post("/api/orders/", payload, format="json")
        resp2 = self.client.post("/api/orders/", payload, format="json")

        self.assertEqual(resp1.status_code, 201)
        self.assertEqual(resp2.status_code, 201)
        self.assertNotEqual(resp1.json()["order_number"], resp2.json()["order_number"])

    def test_null_key_always_creates(self) -> None:
        """Explicit null key behaves like no key."""
        payload = self._order_payload(idempotency_key=None)

        resp1 = self.client.post("/api/orders/", payload, format="json")
        resp2 = self.client.post("/api/orders/", payload, format="json")

        self.assertEqual(resp1.status_code, 201)
        self.assertEqual(resp2.status_code, 201)


@override_settings(TURNSTILE_ENABLED=False)
class TestMollieReplay(TestCase):
    """Characterization van de Mollie-tak in de idempotency-replay.

    Legt het huidige gedrag vast van ``create_order_view`` (``webshop_order.py:82-121``)
    vóór de gelaagde refactor: bij een replay van een bestaande Mollie-order wordt de
    ``checkout_url`` opnieuw opgehaald via de rauwe Mollie-client, en een fout in die
    lookup is fail-open (200 zónder checkout_url). Scheidsrechter voor de latere
    extractie-commits; het gedrag moet byte-voor-byte identiek blijven.
    """

    # Vaste order_date: de replay-tak raakt geen datums, dus een constante houdt de
    # fixture volledig deterministisch (geen live-klok).
    _ORDER_DATE = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.vat, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.09")}
        )
        self.category, _ = PriceCategory.objects.get_or_create(
            slug="retail", tenant=self.tenant, defaults={"name": "Retail"}
        )
        self.category.allowed_payment_methods = ["mollie", "cod", "on_account"]
        self.category.save(update_fields=["allowed_payment_methods"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat
        )
        ProductPrice.objects.create(
            product=self.product, category=self.category, price=Decimal("3.50")
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )
        self.client = APIClient()

    def _order_payload(self, **overrides: Any) -> dict[str, Any]:
        """Base cod payload; alleen de key/overrides variëren per test."""
        payload = {
            "customer_name": "Test Klant",
            "customer_email": "test@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": (date.today() + timedelta(days=2)).isoformat(),
            "pickup_location_id": self.location.pk,
        }
        payload.update(overrides)
        return payload

    def _make_mollie_order(
        self, tenant: Tenant, key: str, *, with_pending_payment: bool = True
    ) -> Order:
        """Bouw een bestaande Mollie-order (+ optioneel pending payment) via de ORM.

        Direct via de ORM zodat de replay-tak los van het create-pad (en los van de
        Mollie-key-guard, die ná de replay draait) gekarakteriseerd wordt.
        """
        # Customer.save() vult price_category vanuit de retail-categorie van de tenant;
        # bij een tweede tenant (cross-tenant-test) bestaat die nog niet.
        PriceCategory.objects.get_or_create(
            slug="retail", tenant=tenant, defaults={"name": "Retail"}
        )
        customer = Customer.objects.create(
            tenant=tenant, name="Test Klant", email="test@example.com", phone="0612345678"
        )
        order = Order.objects.create(
            tenant=tenant,
            customer=customer,
            order_number="BLU-2026-0001",
            status="pending",
            payment_method="mollie",
            fulfilment_type="pickup",
            order_date=self._ORDER_DATE,
            total=Decimal("3.50"),
            total_tax=Decimal("0.29"),
            idempotency_key=key,
        )
        if with_pending_payment:
            order.payments.create(
                status="pending",
                mollie_payment_id="tr_TESTREPLAY",
                amount=Decimal("3.50"),
            )
        return order

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_mollie_replay_returns_checkout_url(self, mock_service_class: MagicMock) -> None:
        """Replay van een Mollie-order met pending payment geeft 200 + checkout_url."""
        key = str(uuid.uuid4())
        self._make_mollie_order(self.tenant, key)
        mock_service_class.return_value.get_pending_checkout_url.return_value = (
            "https://mollie.com/checkout/replay123"
        )

        resp = self.client.post(
            "/api/orders/", self._order_payload(idempotency_key=key), format="json"
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["checkout_url"], "https://mollie.com/checkout/replay123")
        self.assertEqual(Order.objects.filter(idempotency_key=key).count(), 1)

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_mollie_replay_lookup_failure_is_fail_open(self, mock_service_class: MagicMock) -> None:
        """Faalt de Mollie-lookup, dan 200 zónder checkout_url (huidig fail-open-gedrag)."""
        key = str(uuid.uuid4())
        self._make_mollie_order(self.tenant, key)
        # get_pending_checkout_url is zelf fail-open: elke Mollie-fout wordt binnen de
        # helper afgevangen tot None. De view geeft dan 200 zónder checkout_url.
        mock_service_class.return_value.get_pending_checkout_url.return_value = None

        resp = self.client.post(
            "/api/orders/", self._order_payload(idempotency_key=key), format="json"
        )

        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("checkout_url", resp.json())
        self.assertEqual(resp.json()["order_number"], "BLU-2026-0001")

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_mollie_first_201_then_replay_200(self, mock_service_class: MagicMock) -> None:
        """Statuscode-contract: eerste Mollie-submit 201, replay met dezelfde key 200."""
        self.tenant.mollie_api_key = "test_replay_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        # Zowel de create-payment (eerste submit) als de replay-lookup (tweede submit)
        # lopen sinds COMMIT_6 via orders.services.webshop_checkout.PaymentService.
        # get_pending_checkout_url MOET een echte waarde geven: een kale MagicMock in
        # de JSON-response is een geheugenbom (zie plan-tripwire COMMIT_2/6).
        mock_service_class.return_value.create_payment.return_value = (
            MagicMock(),
            "https://mollie.com/checkout/first",
        )
        mock_service_class.return_value.get_pending_checkout_url.return_value = None
        key = str(uuid.uuid4())
        payload = self._order_payload(payment_method="mollie", idempotency_key=key)

        resp1 = self.client.post("/api/orders/", payload, format="json")
        resp2 = self.client.post("/api/orders/", payload, format="json")

        self.assertEqual(resp1.status_code, 201)
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(Order.objects.filter(idempotency_key=key).count(), 1)

    def test_cross_tenant_key_is_not_replayed(self) -> None:
        """Key van een andere tenant geeft geen replay: nieuwe order, 201 (tenant-isolatie)."""
        other_tenant = Tenant.objects.create(name="Andere Bakker", slug="andere-idem")
        key = str(uuid.uuid4())
        self._make_mollie_order(other_tenant, key, with_pending_payment=False)

        resp = self.client.post(
            "/api/orders/", self._order_payload(idempotency_key=key), format="json"
        )

        self.assertEqual(resp.status_code, 201)
        # Order van de andere tenant blijft staan; die van deze tenant komt erbij.
        self.assertEqual(Order.objects.filter(idempotency_key=key).count(), 2)
        self.assertEqual(Order.objects.filter(idempotency_key=key, tenant=self.tenant).count(), 1)
