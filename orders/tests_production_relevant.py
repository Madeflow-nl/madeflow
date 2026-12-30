"""
Tests for production_relevant helpers in orders/utils.py.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, cast

from django.test import TestCase
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.utils import is_production_relevant, production_relevant_q


class MockOrder:
    """Simple mock order for testing is_production_relevant()."""

    def __init__(self, status: str) -> None:
        self.status = status


class IsProductionRelevantTests(TestCase):
    """Tests for is_production_relevant() helper function."""

    def test_processing_is_relevant(self) -> None:
        """Processing status is production-relevant."""
        order = MockOrder(status="processing")
        self.assertTrue(is_production_relevant(cast(Any, order)))

    def test_ready_pickup_is_relevant(self) -> None:
        """Ready-pickup orders should be included in production overview."""
        order = MockOrder(status="ready_pickup")
        self.assertTrue(is_production_relevant(cast(Any, order)))

    def test_ready_shipping_is_relevant(self) -> None:
        """Ready-shipping orders should be included in production overview."""
        order = MockOrder(status="ready_shipping")
        self.assertTrue(is_production_relevant(cast(Any, order)))

    def test_completed_not_relevant(self) -> None:
        """Completed status is NOT production-relevant (already done)."""
        order = MockOrder(status="completed")
        self.assertFalse(is_production_relevant(cast(Any, order)))

    def test_cancelled_not_relevant(self) -> None:
        """Cancelled status is NOT production-relevant."""
        order = MockOrder(status="cancelled")
        self.assertFalse(is_production_relevant(cast(Any, order)))

    def test_pending_not_relevant(self) -> None:
        """Pending status is NOT production-relevant."""
        order = MockOrder(status="pending")
        self.assertFalse(is_production_relevant(cast(Any, order)))


class ProductionRelevantQTests(TestCase):
    """Tests for production_relevant_q() Q filter with database queries."""

    tenant: Tenant
    location: PickupLocation
    customer: Customer

    @classmethod
    def setUpTestData(cls) -> None:
        """Create test data for Q filter tests."""
        cls.tenant = Tenant.objects.get(pk=1)
        cls.location = PickupLocation.objects.create(name="Test Location", tenant=cls.tenant)
        cls.customer = Customer.objects.create(tenant=cls.tenant, name="Test Customer")

    def _create_order(self, status: str) -> Order:
        """Helper to create test orders."""
        return Order.objects.create(
            tenant=self.tenant,
            status=status,
            pickup_location=self.location,
            pickup_date=date.today(),
            order_date=timezone.now(),
            customer=self.customer,
            total=Decimal("10.00"),
        )

    def test_processing_found(self) -> None:
        """Processing orders are found by Q filter."""
        order = self._create_order(status="processing")
        qs = Order.objects.filter(production_relevant_q())
        self.assertIn(order, qs)

    def test_ready_pickup_found(self) -> None:
        """Ready-pickup orders are found by Q filter."""
        order = self._create_order(status="ready_pickup")
        qs = Order.objects.filter(production_relevant_q())
        self.assertIn(order, qs)

    def test_ready_shipping_found(self) -> None:
        """Ready-shipping orders are found by Q filter."""
        order = self._create_order(status="ready_shipping")
        qs = Order.objects.filter(production_relevant_q())
        self.assertIn(order, qs)

    def test_completed_not_found(self) -> None:
        """Completed orders are NOT found by Q filter (already done)."""
        order = self._create_order(status="completed")
        qs = Order.objects.filter(production_relevant_q())
        self.assertNotIn(order, qs)

    def test_cancelled_not_found(self) -> None:
        """Cancelled orders are NOT found by Q filter."""
        order = self._create_order(status="cancelled")
        qs = Order.objects.filter(production_relevant_q())
        self.assertNotIn(order, qs)

    def test_pending_not_found(self) -> None:
        """Pending orders are NOT found by Q filter."""
        order = self._create_order(status="pending")
        qs = Order.objects.filter(production_relevant_q())
        self.assertNotIn(order, qs)


class DisplayStatusTests(TestCase):
    """Tests for Order.display_status property."""

    tenant: Tenant
    location: PickupLocation
    customer: Customer

    @classmethod
    def setUpTestData(cls) -> None:
        """Create test data for display_status tests."""
        cls.tenant = Tenant.objects.get(pk=1)
        cls.location = PickupLocation.objects.create(name="Test Location DS", tenant=cls.tenant)
        cls.customer = Customer.objects.create(tenant=cls.tenant, name="Test Customer DS")

    def _create_order(self, status: str, payment_method: str = "") -> Order:
        """Helper to create test orders."""
        return Order.objects.create(
            tenant=self.tenant,
            status=status,
            payment_method=payment_method,
            pickup_location=self.location,
            pickup_date=date.today(),
            order_date=timezone.now(),
            customer=self.customer,
            total=Decimal("10.00"),
        )

    def test_processing_shows_in_behandeling_label(self) -> None:
        """Processing status shows Dutch label from STATUS_CHOICES."""
        order = self._create_order(status="processing")
        self.assertEqual(order.display_status, "In behandeling")

    def test_completed_shows_afgerond_label(self) -> None:
        """Completed status shows Dutch label from STATUS_CHOICES."""
        order = self._create_order(status="completed")
        self.assertEqual(order.display_status, "Afgerond")

    def test_split_parent_retains_real_status(self) -> None:
        """Split parent order retains its real status."""
        order = self._create_order(status="processing")
        order.is_split_parent = True
        order.save()
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")
        self.assertEqual(order.display_status, "In behandeling")
        self.assertTrue(order.is_split_parent)


class SplitParentBooleanTests(TestCase):
    """Tests for is_split_parent boolean field on Order."""

    tenant: Tenant
    location: PickupLocation
    customer: Customer

    @classmethod
    def setUpTestData(cls) -> None:
        """Create test data."""
        cls.tenant = Tenant.objects.get(pk=1)
        cls.location = PickupLocation.objects.create(name="Test Location SPB", tenant=cls.tenant)
        cls.customer = Customer.objects.create(tenant=cls.tenant, name="Test Customer SPB")

    def _create_order(self, status: str = "processing") -> Order:
        """Helper to create test orders."""
        return Order.objects.create(
            tenant=self.tenant,
            status=status,
            pickup_location=self.location,
            pickup_date=date.today(),
            order_date=timezone.now(),
            customer=self.customer,
            total=Decimal("10.00"),
        )

    def test_is_split_parent_default_false(self) -> None:
        """New orders have is_split_parent=False by default."""
        order = self._create_order()
        self.assertFalse(order.is_split_parent)

    def test_split_parent_order_has_boolean_true(self) -> None:
        """Split parent order has is_split_parent=True."""
        order = self._create_order()
        order.is_split_parent = True
        order.save()
        order.refresh_from_db()
        self.assertTrue(order.is_split_parent)

    def test_split_parent_retains_real_status_processing(self) -> None:
        """Split parent with processing status retains that status."""
        order = self._create_order(status="processing")
        order.is_split_parent = True
        order.save()
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")
        self.assertTrue(order.is_split_parent)

    def test_split_parent_retains_real_status_completed(self) -> None:
        """Split parent with completed status retains that status."""
        order = self._create_order(status="completed")
        order.is_split_parent = True
        order.save()
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertTrue(order.is_split_parent)


class PaymentMethodChoicesTests(TestCase):
    """Tests for payment_method choices on Order."""

    tenant: Tenant
    location: PickupLocation
    customer: Customer

    @classmethod
    def setUpTestData(cls) -> None:
        """Create test data."""
        cls.tenant = Tenant.objects.get(pk=1)
        cls.location = PickupLocation.objects.create(name="Test Location PMC", tenant=cls.tenant)
        cls.customer = Customer.objects.create(tenant=cls.tenant, name="Test Customer PMC")

    def _create_order(self, payment_method: str = "") -> Order:
        """Helper to create test orders."""
        return Order.objects.create(
            tenant=self.tenant,
            status="processing",
            payment_method=payment_method,
            pickup_location=self.location,
            pickup_date=date.today(),
            order_date=timezone.now(),
            customer=self.customer,
            total=Decimal("10.00"),
        )

    def test_payment_method_choices_valid(self) -> None:
        """All four payment method choices are valid."""
        valid_methods = ["mollie", "cod", "on_account", "not_paid"]
        for method in valid_methods:
            order = self._create_order(payment_method=method)
            self.assertEqual(order.payment_method, method)

    def test_payment_method_mollie(self) -> None:
        """Can create order with mollie payment method."""
        order = self._create_order(payment_method="mollie")
        self.assertEqual(order.payment_method, "mollie")

    def test_payment_method_cod(self) -> None:
        """Can create order with cod payment method."""
        order = self._create_order(payment_method="cod")
        self.assertEqual(order.payment_method, "cod")

    def test_payment_method_on_account(self) -> None:
        """Can create order with on_account payment method."""
        order = self._create_order(payment_method="on_account")
        self.assertEqual(order.payment_method, "on_account")

    def test_payment_method_not_paid(self) -> None:
        """Can create order with not_paid payment method."""
        order = self._create_order(payment_method="not_paid")
        self.assertEqual(order.payment_method, "not_paid")

    def test_all_choices_exist(self) -> None:
        """PAYMENT_METHOD_CHOICES bevat de basis-4 + de kassa-instrumenten
        contant/pin (COMMIT_3, additief) + bitcoin (webshop-checkout,
        PLAN_BITCOIN_BETAALMETHODE) + ccv (pin op een CCV-terminal, CCV_1c) + cadeaubon
        (betaald met een cadeaubon, PLAN_KASSA_CADEAUBON)."""
        from orders.models import Order

        choices = Order.PAYMENT_METHOD_CHOICES
        choice_values = [c[0] for c in choices]
        self.assertEqual(len(choices), 9)
        for method in (
            "mollie",
            "cod",
            "contant",
            "pin",
            "on_account",
            "not_paid",
            "bitcoin",
            "ccv",
            "cadeaubon",
        ):
            self.assertIn(method, choice_values)


class OrderStatusChoicesTests(TestCase):
    """Tests for status choices on Order."""

    def test_eight_statuses_exist(self) -> None:
        """STATUS_CHOICES contains exactly 8 options (on-hold removed)."""
        from orders.models import Order

        choices = Order.STATUS_CHOICES
        self.assertEqual(len(choices), 8)

    def test_no_split_parent_status(self) -> None:
        """STATUS_CHOICES does not contain 'split_parent'."""
        from orders.models import Order

        choices = Order.STATUS_CHOICES
        choice_values = [c[0] for c in choices]
        self.assertNotIn("split_parent", choice_values)

    def test_all_expected_statuses_exist(self) -> None:
        """All expected statuses are present in STATUS_CHOICES."""
        from orders.models import Order

        choices = Order.STATUS_CHOICES
        choice_values = [c[0] for c in choices]
        expected = [
            "pending",
            "processing",
            "ready_pickup",
            "ready_shipping",
            "completed",
            "cancelled",
            "refunded",
            "failed",
        ]
        for status in expected:
            self.assertIn(status, choice_values)
