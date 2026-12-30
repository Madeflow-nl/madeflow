"""Tests voor modus "Nieuwe bestelling" (order voor later, COMMIT_4c)."""

from __future__ import annotations

import json
from datetime import time, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from kassa.services.checkout import place_order_for_later
from orders.models import Order, PickupLocation, PickupSlot
from payments.models import Payment
from products.models import Product, ProductPrice


class PlaceOrderServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )
        self.pickup_date = timezone.localdate() + timedelta(days=2)

    def _data(self, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "customer_type": "existing",
            "existing_customer": self.customer.pk,
            "new_customer_name": "",
            "new_customer_email": "",
            "new_customer_phone": "",
            "fulfilment_type": "pickup",
            "pickup_date": self.pickup_date,
            "pickup_location": self.location.pk,
            "pickup_time_start": "",
            "delivery_date": None,
            "address_1": "",
            "postcode": "",
            "city": "",
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "payment": "later",
            "idempotency_key": uuid4(),
        }
        data.update(overrides)
        return data

    def test_pickup_later_creates_unpaid_processing_order(self) -> None:
        result = place_order_for_later(tenant=self.tenant, data=self._data())
        order = result.order
        self.assertEqual(order.fulfilment_type, "pickup")
        self.assertEqual(order.pickup_date, self.pickup_date)
        self.assertEqual(order.payment_method, "cod")
        self.assertEqual(order.status, "processing")
        self.assertFalse(order.payments.filter(status="paid").exists())

    def test_pickup_paid_contant(self) -> None:
        result = place_order_for_later(tenant=self.tenant, data=self._data(payment="contant"))
        order = result.order
        self.assertEqual(order.payment_method, "contant")
        self.assertEqual(order.status, "processing")
        self.assertEqual(Payment.objects.filter(order=order, status="paid").count(), 1)

    def test_delivery_with_address(self) -> None:
        # Delivery vereist een verzendkosten-product (zelfde eis als de webshop).
        shipping = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIP-001",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=shipping, category=self.price_category, price=Decimal("6.95")
        )
        result = place_order_for_later(
            tenant=self.tenant,
            data=self._data(
                fulfilment_type="delivery",
                pickup_date=None,
                pickup_location=None,
                delivery_date=self.pickup_date,
                address_1="Dorpsstraat 1",
                postcode="1234 AB",
                city="Bakkerstad",
            ),
        )
        order = result.order
        self.assertEqual(order.fulfilment_type, "delivery")
        self.assertEqual(order.delivery_date, self.pickup_date)
        self.assertEqual(order.shipping_address_1, "Dorpsstraat 1")
        self.assertEqual(order.shipping_city, "Bakkerstad")

    def test_new_customer_created_and_linked(self) -> None:
        result = place_order_for_later(
            tenant=self.tenant,
            data=self._data(
                customer_type="new",
                existing_customer=None,
                new_customer_name="Nieuwe Klant",
                new_customer_email="nieuw@example.com",
            ),
        )
        self.assertEqual(result.order.customer.name, "Nieuwe Klant")
        self.assertTrue(
            Customer.objects.filter(tenant=self.tenant, email="nieuw@example.com").exists()
        )

    def test_anonymous_uses_counter_customer(self) -> None:
        result = place_order_for_later(
            tenant=self.tenant, data=self._data(customer_type="anonymous", existing_customer=None)
        )
        self.assertTrue(result.order.customer.is_system)

    def test_idempotent(self) -> None:
        key = uuid4()
        r1 = place_order_for_later(tenant=self.tenant, data=self._data(idempotency_key=key))
        r2 = place_order_for_later(tenant=self.tenant, data=self._data(idempotency_key=key))
        self.assertEqual(r1.order.pk, r2.order.pk)
        self.assertFalse(r2.created)


@override_settings(ALLOWED_HOSTS=["*"])
class PlaceOrderViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )
        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.cashier_client = Client()
        self.cashier_client.login(username="kassa1", password="pw")

    def _payload(self, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "customer_type": "anonymous",
            "fulfilment_type": "pickup",
            "pickup_date": str(timezone.localdate() + timedelta(days=2)),
            "pickup_location": self.location.pk,
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "payment": "later",
            "idempotency_key": str(uuid4()),
        }
        data.update(overrides)
        return data

    def test_cashier_places_order(self) -> None:
        resp = self.cashier_client.post(
            "/api/place-order/",
            data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["created"])
        self.assertTrue(
            Order.objects.filter(pk=body["order_id"], fulfilment_type="pickup").exists()
        )

    def test_pickup_without_date_rejected(self) -> None:
        resp = self.cashier_client.post(
            "/api/place-order/",
            data=json.dumps(self._payload(pickup_date=None)),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 400)

    def test_non_cashier_forbidden(self) -> None:
        User.objects.create_user(username="norole4", password="pw")  # noqa: S106
        client = Client()
        client.login(username="norole4", password="pw")
        resp = client.post(
            "/api/place-order/",
            data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 403)


class PlaceOrderServiceSlotTests(MadeFlowTestCase):
    """COMMIT_2b: fail-closed slot-vangnet in place_order_for_later."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            type="shop",
            is_active=True,
            time_slots_enabled=True,
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )
        self.pickup_date = timezone.localdate() + timedelta(days=7)
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=self.pickup_date.isoweekday(),
            start_time=time(10, 0),
            end_time=time(11, 0),
        )

    def _data(self, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "customer_type": "existing",
            "existing_customer": self.customer.pk,
            "fulfilment_type": "pickup",
            "pickup_date": self.pickup_date,
            "pickup_location": self.location.pk,
            "pickup_time_start": "10:00",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "payment": "later",
            "idempotency_key": uuid4(),
        }
        data.update(overrides)
        return data

    def test_valid_slot_creates_order(self) -> None:
        result = place_order_for_later(tenant=self.tenant, data=self._data())
        self.assertEqual(result.order.pickup_time_start, time(10, 0))

    def test_invalid_slot_raises(self) -> None:
        with self.assertRaises(ValueError):
            place_order_for_later(tenant=self.tenant, data=self._data(pickup_time_start="13:00"))

    def test_empty_slot_when_enabled_raises(self) -> None:
        with self.assertRaises(ValueError):
            place_order_for_later(tenant=self.tenant, data=self._data(pickup_time_start=""))


@override_settings(ALLOWED_HOSTS=["*"])
class AvailableDatesKassaHostTests(MadeFlowTestCase):
    """COMMIT_1: het webshop available-dates-endpoint, gemount op de kassa-host.

    Kale mount (geen nieuwe businesslogica); de tenant komt uit de host via de
    middleware. De kassa-datumkiezer (COMMIT_2) is de enige consumer.
    """

    def setUp(self) -> None:
        super().setUp()
        # Tenant A: eigen domein + kassa-host; locatie alleen op zaterdag open.
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        PickupLocation.objects.create(
            tenant=self.tenant, name="Markt", type="market", is_active=True, open_days=[6]
        )

        # Tweede tenant: eigen domein + kassa-host; locatie alleen op maandag open.
        self.other = Tenant.objects.create(
            name="Ander", slug="ander", domain="anderebakker.nl", domain_verified=True
        )
        self.other_kassa_host = "kassa.anderebakker.nl"
        PickupLocation.objects.create(
            tenant=self.other, name="Winkel", type="shop", is_active=True, open_days=[1]
        )

        TenantRoutingMiddleware.invalidate_cache()
        self.api = Client()

    def _get(self, host: str, **params: str) -> Any:
        return self.api.get("/api/available-dates/", params, HTTP_HOST=host)

    def test_reachable_on_kassa_host(self) -> None:
        resp = self._get(self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsInstance(data, list)
        self.assertTrue(data)
        self.assertIn("date", data[0])
        self.assertIn("day", data[0])

    def test_with_closed_returns_object_form(self) -> None:
        # De kassa-kalender (COMMIT_2) gebruikt ?with_closed=1 voor de gesloten dagen.
        resp = self._get(self.kassa_host, with_closed="1")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIn("available_dates", body)
        self.assertIn("closed_dates", body)

    def test_tenant_isolation(self) -> None:
        # Tenant A (za) ziet enkel zaterdagen; tenant B (ma) enkel maandagen,
        # elk via de eigen kassa-host -> scoping via request.tenant, geen lek.
        days_a = {item["day"] for item in self._get(self.kassa_host).json()}
        days_b = {item["day"] for item in self._get(self.other_kassa_host).json()}
        self.assertTrue(days_a, "Tenant A verwacht beschikbare datums")
        self.assertTrue(days_b, "Tenant B verwacht beschikbare datums")
        self.assertTrue(days_a <= {"Saturday"}, f"Tenant A onverwacht: {days_a}")
        self.assertTrue(days_b <= {"Monday"}, f"Tenant B onverwacht: {days_b}")
        self.assertNotEqual(days_a, days_b)
