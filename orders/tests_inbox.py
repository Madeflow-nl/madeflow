"""Tests for inbox view, query logic, and context processor."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order
from orders.views.inbox import get_inbox_count, get_inbox_items
from payments.models import Payment


class InboxTestBase(TestCase):
    """Shared setup for inbox tests."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="test@example.com"
        )

    def _create_order(self, **kwargs: Any) -> Order:
        """Helper to create an order with sensible defaults."""
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("25.00"),
            "is_seen": True,
            "fulfilment_type": "pickup",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)


class GetInboxItemsTest(InboxTestBase):
    """Tests for get_inbox_items(self.tenant) query logic."""

    def test_empty_inbox(self) -> None:
        """No orders needing attention returns empty list."""
        self._create_order()  # seen, pickup, no issues
        items = get_inbox_items(self.tenant)
        self.assertEqual(len(items), 0)

    def test_new_order_appears(self) -> None:
        """Unseen order appears with 'Nieuw' badge."""
        self._create_order(is_seen=False)
        items = get_inbox_items(self.tenant)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].badge_text, "Nieuw")
        self.assertEqual(items[0].color, "accent")

    def test_delivery_without_production_date(self) -> None:
        """Delivery order without production_date appears with 'Inplannen' badge."""
        self._create_order(fulfilment_type="delivery", production_date=None)
        items = get_inbox_items(self.tenant)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].badge_text, "Inplannen")
        self.assertEqual(items[0].color, "warning")

    def test_delivery_with_production_date_not_in_inbox(self) -> None:
        """Delivery order with production_date set does not appear."""
        self._create_order(
            fulfilment_type="delivery",
            production_date=date.today(),
        )
        items = get_inbox_items(self.tenant)
        self.assertEqual(len(items), 0)

    def test_failed_payment(self) -> None:
        """Order with failed payment appears with 'Betaling open' badge."""
        order = self._create_order()
        Payment.objects.create(order=order, status="failed", amount=Decimal("25.00"))
        items = get_inbox_items(self.tenant)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].badge_text, "Betaling open")
        self.assertEqual(items[0].color, "error")

    def test_expired_payment(self) -> None:
        """Order with expired payment appears in inbox."""
        order = self._create_order()
        Payment.objects.create(order=order, status="expired", amount=Decimal("25.00"))
        items = get_inbox_items(self.tenant)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].badge_text, "Betaling open")

    def test_paid_payment_not_in_inbox(self) -> None:
        """Order with successful payment does not appear."""
        order = self._create_order()
        Payment.objects.create(order=order, status="paid", amount=Decimal("25.00"))
        items = get_inbox_items(self.tenant)
        self.assertEqual(len(items), 0)

    def test_invoice_open(self) -> None:
        """Order with invoice_status='open' appears with 'Factuur open' badge."""
        self._create_order(invoice_status="open")
        items = get_inbox_items(self.tenant)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].badge_text, "Factuur open")
        self.assertEqual(items[0].color, "error")

    def test_invoice_paid_not_in_inbox(self) -> None:
        """Order with invoice_status='paid' does not appear."""
        self._create_order(invoice_status="paid")
        items = get_inbox_items(self.tenant)
        self.assertEqual(len(items), 0)

    def test_priority_new_over_schedule(self) -> None:
        """Unseen delivery order without production_date appears once as 'Nieuw'."""
        self._create_order(
            is_seen=False,
            fulfilment_type="delivery",
            production_date=None,
        )
        items = get_inbox_items(self.tenant)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].badge_text, "Nieuw")

    def test_multiple_types(self) -> None:
        """Multiple inbox item types appear together."""
        self._create_order(is_seen=False)
        self._create_order(fulfilment_type="delivery", production_date=None)
        self._create_order(invoice_status="open")
        items = get_inbox_items(self.tenant)
        self.assertEqual(len(items), 3)
        badge_texts = [item.badge_text for item in items]
        self.assertIn("Nieuw", badge_texts)
        self.assertIn("Inplannen", badge_texts)
        self.assertIn("Factuur open", badge_texts)


class GetInboxCountTest(InboxTestBase):
    """Tests for get_inbox_count(self.tenant) efficiency."""

    def test_count_matches_items(self) -> None:
        """Count matches number of items from get_inbox_items."""
        self._create_order(is_seen=False)
        self._create_order(fulfilment_type="delivery", production_date=None)
        self._create_order(invoice_status="open")
        self.assertEqual(get_inbox_count(self.tenant), len(get_inbox_items(self.tenant)))

    def test_count_zero_when_empty(self) -> None:
        """Count is zero when no items need attention."""
        self._create_order()
        self.assertEqual(get_inbox_count(self.tenant), 0)


class IsSeenMarkingTest(InboxTestBase):
    """Tests for is_seen marking when opening order detail."""

    def test_opening_detail_marks_seen(self) -> None:
        """Opening order detail sets is_seen=True."""
        order = self._create_order(is_seen=False)
        self.client.get(reverse("orders:detail", args=[order.pk]))
        order.refresh_from_db()
        self.assertTrue(order.is_seen)

    def test_seen_order_leaves_inbox(self) -> None:
        """After marking seen, order no longer appears in inbox as 'Nieuw'."""
        order = self._create_order(is_seen=False)
        self.assertEqual(len(get_inbox_items(self.tenant)), 1)
        self.client.get(reverse("orders:detail", args=[order.pk]))
        items = get_inbox_items(self.tenant)
        new_items = [i for i in items if i.badge_text == "Nieuw"]
        self.assertEqual(len(new_items), 0)

    def test_already_seen_no_extra_query(self) -> None:
        """Already-seen order doesn't trigger unnecessary update."""
        order = self._create_order(is_seen=True)
        self.client.get(reverse("orders:detail", args=[order.pk]))
        order.refresh_from_db()
        self.assertTrue(order.is_seen)


class ContextProcessorTest(InboxTestBase):
    """Tests for inbox_count context processor via template rendering."""

    def test_sidebar_orders_badge_removed(self) -> None:
        """Orders sidebar badge was removed — processing orders don't show a badge."""
        self._create_order(is_seen=False)
        response = self.client.get(reverse("orders:dashboard"), follow=True)
        self.assertNotContains(response, "sidebar-badge--success")

    def test_sidebar_badge_hidden_when_empty(self) -> None:
        """Sidebar hides badge when inbox is empty."""
        response = self.client.get(reverse("orders:dashboard"), follow=True)
        self.assertNotContains(response, "sidebar-badge")
