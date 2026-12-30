"""
Tests for Order model fields, OrderLine total price, OrderSplitService,
AJAX responses, and order remark properties.

Split from orders/tests.py — pure move, no logic changes.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class OrderLineTotalPriceTests(TestCase):
    """Tests for OrderLine total_price behavior."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Customer",
            email="vat@example.com",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Test Product",
            sku="TEST-001",
            is_active=True,
        )

    def test_orderline_save_does_not_overwrite_existing_total_price(self) -> None:
        """
        OrderLine.save should NOT overwrite total_price when it is already set.

        This ensures we preserve authoritative line totals,
        even if they differ slightly from unit_price x quantity due to rounding.
        """
        today = date.today()
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=None,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

        line = OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.01"),  # intentionally not 5.00 * 2
        )

        line.refresh_from_db()
        self.assertEqual(line.total_price, Decimal("10.01"))

    def test_orderline_save_populates_total_price_when_missing(self) -> None:
        """
        OrderLine.save should still derive total_price from unit_price x quantity
        when total_price is not provided.
        """
        today = date.today()
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=None,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

        line = OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
        )

        line.refresh_from_db()
        self.assertEqual(line.total_price, Decimal("7.50"))


class OrderPlatformFieldsTests(TestCase):
    """Tests for Order platform fields."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Platform Test Klant",
            email="platform@example.com",
        )

    def _create_order(self, **kwargs: Any) -> Order:
        """Helper to create an order with defaults."""
        defaults: dict[str, Any] = {
            "customer": self.customer,
            "pickup_date": date(2026, 2, 10),
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("25.00"),
        }
        defaults.update(kwargs)
        return Order.objects.create(tenant=self.tenant, **defaults)

    def test_fulfilment_type_default_is_pickup(self) -> None:
        """Order without fulfilment_type has default 'pickup'."""
        order = self._create_order()
        order.refresh_from_db()
        self.assertEqual(order.fulfilment_type, "pickup")

    def test_fulfilment_type_choices(self) -> None:
        """All three fulfilment_type values are valid."""
        for choice in ["pickup", "delivery", "counter"]:
            order = self._create_order(fulfilment_type=choice)
            order.refresh_from_db()
            self.assertEqual(order.fulfilment_type, choice)

    def test_production_date_nullable(self) -> None:
        """Order without production_date has None."""
        order = self._create_order()
        order.refresh_from_db()
        self.assertIsNone(order.production_date)

    def test_production_date_can_be_set(self) -> None:
        """production_date can be set and retrieved."""
        prod_date = date(2026, 2, 9)
        order = self._create_order(production_date=prod_date)
        order.refresh_from_db()
        self.assertEqual(order.production_date, prod_date)

    def test_is_seen_default_false(self) -> None:
        """Order has is_seen=False by default."""
        order = self._create_order()
        order.refresh_from_db()
        self.assertFalse(order.is_seen)

    def test_tracking_token_set_and_lookup(self) -> None:
        """set_tracking_token and get_by_tracking_token work correctly."""
        order = self._create_order()
        plain_token = order.set_tracking_token()
        order.save()

        found = Order.get_by_tracking_token(plain_token, tenant=self.tenant)
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.pk, order.pk)

    def test_tracking_token_stores_plaintext_and_hash(self) -> None:
        """set_tracking_token stores both plaintext UUID and SHA256 hash."""
        order = self._create_order()
        plain_token = order.set_tracking_token()
        order.save()
        order.refresh_from_db()

        self.assertEqual(str(order.tracking_token), plain_token)
        self.assertNotEqual(order.tracking_token_hash, plain_token)
        assert order.tracking_token_hash is not None
        self.assertEqual(len(order.tracking_token_hash), 64)  # SHA256 hex

    def test_tracking_token_wrong_token_returns_none(self) -> None:
        """get_by_tracking_token with wrong token returns None."""
        order = self._create_order()
        order.set_tracking_token()
        order.save()

        found = Order.get_by_tracking_token("nonsense", tenant=self.tenant)
        self.assertIsNone(found)

    def test_tracking_token_hash_unique(self) -> None:
        """Duplicate tracking_token_hash raises IntegrityError."""
        order1 = self._create_order()
        order1.tracking_token_hash = "a" * 64
        order1.save()

        order2 = self._create_order()
        order2.tracking_token_hash = "a" * 64
        with self.assertRaises(IntegrityError):
            order2.save()

    def test_multiple_orders_get_unique_tokens(self) -> None:
        """Multiple orders each get their own unique tracking token."""
        order1 = self._create_order()
        order2 = self._create_order()
        self.assertIsNotNone(order1.tracking_token)
        self.assertIsNotNone(order2.tracking_token)
        self.assertNotEqual(order1.tracking_token, order2.tracking_token)
        self.assertNotEqual(order1.tracking_token_hash, order2.tracking_token_hash)

    def test_tracking_token_invalid_uuid_returns_none(self) -> None:
        """get_by_tracking_token with invalid UUID string returns None."""
        order = self._create_order()
        order.set_tracking_token()
        order.save()

        self.assertIsNone(Order.get_by_tracking_token("not-a-valid-uuid", tenant=self.tenant))
        self.assertIsNone(Order.get_by_tracking_token("", tenant=self.tenant))
        self.assertIsNone(Order.get_by_tracking_token(None, tenant=self.tenant))  # type: ignore[arg-type]

    def test_tracking_token_unique(self) -> None:
        """Duplicate tracking_token raises IntegrityError."""
        import uuid

        shared_uuid = uuid.uuid4()
        order1 = self._create_order()
        order1.tracking_token = shared_uuid
        order1.save()

        order2 = self._create_order()
        order2.tracking_token = shared_uuid
        with self.assertRaises(IntegrityError):
            order2.save()

    def test_save_generates_tracking_token(self) -> None:
        """New order gets a tracking token automatically on save."""
        order = self._create_order()
        order.refresh_from_db()
        self.assertIsNotNone(order.tracking_token)
        self.assertIsNotNone(order.tracking_token_hash)
        assert order.tracking_token_hash is not None
        self.assertEqual(len(order.tracking_token_hash), 64)

    def test_save_preserves_existing_token(self) -> None:
        """Existing tracking token is not overwritten on save."""
        import uuid

        existing_uuid = uuid.uuid4()
        order = self._create_order(tracking_token=existing_uuid)
        order.save()
        order.refresh_from_db()
        self.assertEqual(order.tracking_token, existing_uuid)


class OrderSplitServiceTests(TestCase):
    """Tests for OrderSplitService, specifically NoneType handling."""

    def setUp(self) -> None:
        """Set up test data."""
        from orders.services.order_split import OrderSplitService

        self.tenant = Tenant.objects.get(pk=1)

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Customer",
            email="test@example.com",
        )

        self.product = Product.objects.create(
            tenant=self.tenant, name="Test Product", sku="TEST-001", is_active=True
        )

        self.location = PickupLocation.objects.create(
            name="Test Shop", type="shop", is_active=True, tenant=self.tenant
        )

        # Create order for split
        self.order = Order.objects.create(
            tenant=self.tenant,
            order_number="1001",
            customer=self.customer,
            pickup_date=date.today(),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("20.00"),
        )

        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=4,
            unit_price=Decimal("5.00"),
            total_price=Decimal("20.00"),
        )

        # Create service
        self.service = OrderSplitService()

    def test_execute_split_creates_child_orders(self) -> None:
        """Test that execute_split creates child orders locally."""
        first_line = self.order.lines.first()
        assert first_line is not None
        result = self.service.execute_split(
            order=self.order,
            child_count=2,
            allocations={first_line.id: {"1": 2, "2": 2}},
            child_pickup_dates={"1": date.today().isoformat(), "2": date.today().isoformat()},
            actor=None,
        )

        self.assertTrue(result.get("split_ok", False))
        self.assertEqual(len(result.get("children", [])), 2)

    def test_split_child_gets_tracking_token(self) -> None:
        """Split child orders get their own tracking token."""
        first_line = self.order.lines.first()
        assert first_line is not None
        result = self.service.execute_split(
            order=self.order,
            child_count=2,
            allocations={first_line.id: {"1": 2, "2": 2}},
            child_pickup_dates={"1": date.today().isoformat(), "2": date.today().isoformat()},
            actor=None,
        )

        self.assertTrue(result.get("split_ok", False))
        children = result.get("children", [])
        for child_info in children:
            child = Order.objects.get(pk=child_info["id"])
            self.assertIsNotNone(child.tracking_token, f"Child {child.pk} has no tracking token")
            self.assertIsNotNone(child.tracking_token_hash)
        # Each child has a unique token
        tokens = [Order.objects.get(pk=c["id"]).tracking_token for c in children]
        self.assertEqual(len(set(tokens)), len(tokens))


class AJAXResponseTests(TestCase):
    """Tests voor AJAX responses op order views."""

    def setUp(self) -> None:
        """Set up test fixtures."""
        self.tenant = Tenant.objects.get(pk=1)

        self.client = Client()
        self.user = User.objects.create_user(
            username="ajaxtest",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="ajaxtest", password="testpass123")

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="AJAX Test Customer",
            email="ajax@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="AJAX Test Location",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

    def _create_order(self, **kwargs: Any) -> Order:
        """Helper to create test orders."""
        defaults: dict[str, Any] = {
            "customer": self.customer,
            "pickup_date": date.today(),
            "pickup_location": self.location,
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("10.00"),
        }
        defaults.update(kwargs)
        return Order.objects.create(tenant=self.tenant, **defaults)

    def test_order_list_api_returns_json(self) -> None:
        """order_list_api retourneert JsonResponse met items/counts/total."""
        self._create_order()
        self._create_order()

        response = self.client.get(
            reverse("orders:api_list"),
            {"show_all": "true"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")

        data = response.json()
        self.assertIn("items", data)
        self.assertIn("counts", data)
        self.assertIn("total", data)
        self.assertGreaterEqual(len(data["items"]), 2)

    def test_order_list_without_ajax_returns_html(self) -> None:
        """order_list zonder AJAX header retourneert normale HTML pagina."""
        self._create_order()

        response = self.client.get(reverse("orders:list"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response["Content-Type"])

    def test_bulk_update_status_ajax_returns_json(self) -> None:
        """bulk_update_status met AJAX header retourneert JsonResponse."""
        order = self._create_order()

        response = self.client.post(
            reverse("orders:bulk_update_status"),
            {"order_ids": [str(order.id)], "new_status": "ready_pickup"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")

        data = response.json()
        self.assertIn("success", data)
        self.assertIn("message", data)
        self.assertTrue(data["success"])

        # Verify order was updated
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

    def test_bulk_update_status_without_ajax_redirects(self) -> None:
        """bulk_update_status zonder AJAX header doet redirect."""
        order = self._create_order()

        response = self.client.post(
            reverse("orders:bulk_update_status"),
            {"order_ids": [str(order.id)], "new_status": "completed"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(getattr(response, "url", ""), reverse("orders:list"))


class OrderRemarkPropertyTests(TestCase):
    """Tests for has_remark and remark_handled properties."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.objects.get(pk=1)

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="remark@example.com",
            phone="020-1234567",
        )
        self.location = PickupLocation.objects.create(
            name="Remark Test Winkel", type="shop", is_active=True, tenant=self.tenant
        )

    def _create_order(self, notes: str | None = None, status: str = "processing") -> Order:
        """Helper to create order with given notes and status."""
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            pickup_location=self.location,
            status=status,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            notes=notes if notes is not None else "",
        )

    def test_has_remark_true_with_notes(self) -> None:
        """Order met notes -> has_remark is True."""
        order = self._create_order(notes="Graag apart inpakken")
        self.assertTrue(order.has_remark)

    def test_has_remark_false_without_notes(self) -> None:
        """Order zonder notes -> has_remark is False."""
        order = self._create_order(notes="")
        self.assertFalse(order.has_remark)

    def test_has_remark_false_with_whitespace_only(self) -> None:
        """Order met alleen spaties/newlines -> has_remark is False."""
        order = self._create_order(notes="   \n\t  ")
        self.assertFalse(order.has_remark)

    def test_has_remark_false_with_none(self) -> None:
        """Order met notes=None (in-memory, not saved) -> has_remark is False."""
        # Test the property with notes=None without saving to DB
        # (notes field is blank=True but not null=True, so we test in-memory)
        order = self._create_order(notes="")
        order.notes = None  # type: ignore[assignment]
        # Don't save - just test the property handles None gracefully
        self.assertFalse(order.has_remark)

    def test_remark_handled_true_when_completed(self) -> None:
        """Order met notes + status completed -> remark_handled is True."""
        order = self._create_order(notes="Opmerking", status="completed")
        self.assertTrue(order.remark_handled)

    def test_remark_handled_true_when_cancelled(self) -> None:
        """Order met notes + status cancelled -> remark_handled is True."""
        order = self._create_order(notes="Opmerking", status="cancelled")
        self.assertTrue(order.remark_handled)

    def test_remark_handled_false_when_processing(self) -> None:
        """Order met notes + status processing -> remark_handled is False."""
        order = self._create_order(notes="Opmerking", status="processing")
        self.assertFalse(order.remark_handled)

    def test_remark_handled_false_when_pending(self) -> None:
        """Order met notes + status pending -> remark_handled is False."""
        order = self._create_order(notes="Opmerking", status="pending")
        self.assertFalse(order.remark_handled)

    def test_remark_handled_false_without_remark(self) -> None:
        """Order zonder notes + status completed -> remark_handled is False."""
        order = self._create_order(notes="", status="completed")
        self.assertFalse(order.remark_handled)
