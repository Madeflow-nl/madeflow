"""Tests for Order.order_number auto-generation."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import IntegrityError
from django.test import TestCase
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation


class OrderNumberTest(TestCase):
    """Tests for the Order.order_number field and auto-generation."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Test Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

    def _create_order(self, **kwargs: Any) -> Order:
        """Create a minimal valid Order."""
        defaults = {
            "tenant": self.tenant,
            "customer": self.customer,
            "pickup_date": timezone.now().date(),
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("10.00"),
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def test_new_order_gets_order_number(self) -> None:
        """New order gets an auto-generated order_number on save."""
        order = self._create_order()
        self.assertIsNotNone(order.order_number)
        self.assertNotEqual(order.order_number, "")

    def test_order_number_format(self) -> None:
        """Order number matches format BLU-{year}-{seq:04d}."""
        order = self._create_order()
        pattern = r"^BLU-\d{4}-\d{4,}$"
        assert order.order_number is not None
        self.assertRegex(order.order_number, pattern)

    def test_order_number_increments(self) -> None:
        """Second order gets next sequence number."""
        order1 = self._create_order()
        order2 = self._create_order()

        # Parse sequence numbers
        assert order1.order_number is not None
        assert order2.order_number is not None
        seq1 = int(order1.order_number.split("-")[-1])
        seq2 = int(order2.order_number.split("-")[-1])

        self.assertEqual(seq2, seq1 + 1)

    def test_existing_order_keeps_number_on_resave(self) -> None:
        """Existing order keeps its order_number when re-saved."""
        order = self._create_order()
        original_number = order.order_number

        order.status = "completed"
        order.save()
        order.refresh_from_db()

        self.assertEqual(order.order_number, original_number)

    def test_order_without_number_no_retroactive_assignment(self) -> None:
        """Order with order_number=None doesn't get assigned on re-save."""
        order = self._create_order()

        # Manually set to None (simulating old data without order_number)
        Order.objects.filter(pk=order.pk).update(order_number=None)
        order.refresh_from_db()

        # Re-save - should not assign because _state.adding is False
        order.status = "completed"
        order.save()
        order.refresh_from_db()

        self.assertIsNone(order.order_number)

    def test_order_number_unique_constraint(self) -> None:
        """Two orders cannot have the same order_number."""
        order1 = self._create_order()

        with self.assertRaises(IntegrityError):
            # Manually create with same order_number
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                pickup_date=timezone.now().date(),
                status="processing",
                order_date=timezone.now(),
                total=Decimal("20.00"),
                order_number=order1.order_number,
            )

    def test_order_number_uses_tenant_prefix(self) -> None:
        """Order number uses the tenant's configured prefix."""
        self.tenant.order_prefix = "KEK"
        self.tenant.save()

        order = self._create_order()
        year = timezone.now().year

        assert order.order_number is not None
        self.assertTrue(
            order.order_number.startswith(f"KEK-{year}-"),
            f"Expected prefix KEK-{year}-, got {order.order_number}",
        )

    def test_order_number_sequential_with_custom_prefix(self) -> None:
        """Sequential orders with custom prefix have incrementing numbers."""
        self.tenant.order_prefix = "TST"
        self.tenant.save()

        order1 = self._create_order()
        order2 = self._create_order()
        order3 = self._create_order()

        assert order1.order_number is not None
        assert order2.order_number is not None
        assert order3.order_number is not None

        seq1 = int(order1.order_number.split("-")[-1])
        seq2 = int(order2.order_number.split("-")[-1])
        seq3 = int(order3.order_number.split("-")[-1])

        self.assertEqual(seq2, seq1 + 1)
        self.assertEqual(seq3, seq2 + 1)

    def test_order_number_default_prefix(self) -> None:
        """Default tenant prefix is BLU for backward compatibility."""
        self.tenant.order_prefix = "BLU"
        self.tenant.save()

        order = self._create_order()
        year = timezone.now().year

        assert order.order_number is not None
        self.assertTrue(
            order.order_number.startswith(f"BLU-{year}-"),
            f"Expected default prefix BLU-{year}-, got {order.order_number}",
        )
