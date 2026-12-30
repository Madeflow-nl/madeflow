"""Tests for dashboard AJAX API endpoints."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, PickupLocation
from payments.models import Payment


class DashboardApiTestBase(TestCase):
    """Shared setup for dashboard API tests."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="test@example.com"
        )
        self.customer_b = Customer.objects.create(
            tenant=self.tenant, name="Bakkerij B", email="b@example.com"
        )
        self.location = PickupLocation.objects.create(
            name="Amsterdam", is_active=True, tenant=self.tenant
        )
        self.location_b = PickupLocation.objects.create(
            name="Rotterdam", is_active=True, tenant=self.tenant
        )

    def _create_order(self, **kwargs: Any) -> Order:
        """Create an order with sensible defaults."""
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "pickup_location": self.location,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "total": Decimal("25.00"),
            "is_seen": True,
            "fulfilment_type": "pickup",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)


class NewOrdersPartialTests(DashboardApiTestBase):
    """Tests for the new-orders AJAX endpoint."""

    def test_returns_html(self) -> None:
        """Endpoint returns status 200 with text/html content type."""
        url = reverse("orders:dashboard_new_orders_partial")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/html; charset=utf-8")

    def test_login_required(self) -> None:
        """Endpoint redirects to login without authentication."""
        self.client.logout()
        url = reverse("orders:dashboard_new_orders_partial")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)  # type: ignore[attr-defined]

    def test_shows_unseen_orders(self) -> None:
        """Only unseen orders appear in the response."""
        self._create_order(is_seen=False, notes="")
        self._create_order(is_seen=True)
        url = reverse("orders:dashboard_new_orders_partial")
        response = self.client.get(url)
        content = response.content.decode()
        self.assertIn('data-count="1"', content)

    def test_period_today(self) -> None:
        """?period=today filters to orders created today."""
        self._create_order(is_seen=False, order_date=timezone.now())
        self._create_order(
            is_seen=False,
            order_date=timezone.now() - timedelta(days=3),
        )
        url = reverse("orders:dashboard_new_orders_partial")
        response = self.client.get(url, {"period": "today"})
        content = response.content.decode()
        self.assertIn('data-count="1"', content)

    def test_period_week(self) -> None:
        """?period=week filters to orders created this week."""
        self._create_order(is_seen=False, order_date=timezone.now())
        self._create_order(
            is_seen=False,
            order_date=timezone.now() - timedelta(days=14),
        )
        url = reverse("orders:dashboard_new_orders_partial")
        response = self.client.get(url, {"period": "week"})
        content = response.content.decode()
        self.assertIn('data-count="1"', content)

    def test_opm_filter(self) -> None:
        """?opm=1 filters to orders with remarks."""
        self._create_order(is_seen=False, notes="Glutenvrij graag")
        self._create_order(is_seen=False, notes="")
        url = reverse("orders:dashboard_new_orders_partial")
        response = self.client.get(url, {"opm": "1"})
        content = response.content.decode()
        self.assertIn('data-count="1"', content)

    def test_sort_location(self) -> None:
        """?sort=location sorts by pickup location name ascending."""
        self._create_order(is_seen=False, pickup_location=self.location_b)
        self._create_order(is_seen=False, pickup_location=self.location)
        url = reverse("orders:dashboard_new_orders_partial")
        response = self.client.get(url, {"sort": "location"})
        content = response.content.decode()
        # Amsterdam should come before Rotterdam
        pos_a = content.find("Amsterdam")
        pos_r = content.find("Rotterdam")
        self.assertGreater(pos_a, -1)
        self.assertGreater(pos_r, -1)
        self.assertLess(pos_a, pos_r)

    def test_sort_location_descending(self) -> None:
        """?sort=-location sorts by pickup location name descending."""
        self._create_order(is_seen=False, pickup_location=self.location_b)
        self._create_order(is_seen=False, pickup_location=self.location)
        url = reverse("orders:dashboard_new_orders_partial")
        response = self.client.get(url, {"sort": "-location"})
        content = response.content.decode()
        pos_a = content.find("Amsterdam")
        pos_r = content.find("Rotterdam")
        self.assertGreater(pos_a, -1)
        self.assertGreater(pos_r, -1)
        self.assertGreater(pos_a, pos_r)

    def test_count_in_response(self) -> None:
        """data-count attribute matches actual order count."""
        for _ in range(3):
            self._create_order(is_seen=False)
        url = reverse("orders:dashboard_new_orders_partial")
        response = self.client.get(url)
        content = response.content.decode()
        self.assertIn('data-count="3"', content)


class ActionRequiredPartialTests(DashboardApiTestBase):
    """Tests for the action-required AJAX endpoint."""

    def test_returns_html(self) -> None:
        """Endpoint returns status 200 with text/html content type."""
        url = reverse("orders:dashboard_action_required_partial")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/html; charset=utf-8")

    def test_login_required(self) -> None:
        """Endpoint redirects to login without authentication."""
        self.client.logout()
        url = reverse("orders:dashboard_action_required_partial")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)  # type: ignore[attr-defined]

    def test_shows_action_items(self) -> None:
        """Action items (not new orders) appear in response."""
        # Create a delivery order without production_date = "Inplannen"
        self._create_order(
            fulfilment_type="delivery",
            production_date=None,
            is_seen=True,
        )
        url = reverse("orders:dashboard_action_required_partial")
        response = self.client.get(url)
        content = response.content.decode()
        self.assertIn("Inplannen", content)

    def test_excludes_new_orders(self) -> None:
        """New (unseen) orders do not appear as action items."""
        self._create_order(is_seen=False)
        url = reverse("orders:dashboard_action_required_partial")
        response = self.client.get(url)
        content = response.content.decode()
        self.assertIn('data-count="0"', content)


class ContactPartialTests(DashboardApiTestBase):
    """Tests for the contact AJAX endpoint."""

    def test_returns_html(self) -> None:
        """Endpoint returns status 200 with text/html content type."""
        url = reverse("orders:dashboard_contact_partial")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/html; charset=utf-8")

    def test_login_required(self) -> None:
        """Endpoint redirects to login without authentication."""
        self.client.logout()
        url = reverse("orders:dashboard_contact_partial")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)  # type: ignore[attr-defined]

    def test_placeholder_count(self) -> None:
        """Contact section shows count 0 (placeholder)."""
        url = reverse("orders:dashboard_contact_partial")
        response = self.client.get(url)
        content = response.content.decode()
        self.assertIn('data-count="0"', content)

    def test_contact_status_unread(self) -> None:
        """Endpoint accepts status=unread without error."""
        url = reverse("orders:dashboard_contact_partial")
        response = self.client.get(url, {"status": "unread"})
        self.assertEqual(response.status_code, 200)
        self.assertIn('data-count="0"', response.content.decode())

    def test_contact_status_answered(self) -> None:
        """Endpoint accepts status=answered without error."""
        url = reverse("orders:dashboard_contact_partial")
        response = self.client.get(url, {"status": "answered"})
        self.assertEqual(response.status_code, 200)

    def test_contact_status_all(self) -> None:
        """Endpoint accepts status=all without error."""
        url = reverse("orders:dashboard_contact_partial")
        response = self.client.get(url, {"status": "all"})
        self.assertEqual(response.status_code, 200)

    def test_contact_no_opm_param(self) -> None:
        """opm parameter is accepted but has no effect (no crash)."""
        url = reverse("orders:dashboard_contact_partial")
        response = self.client.get(url, {"opm": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertIn('data-count="0"', response.content.decode())

    def test_contact_sort_whitelist(self) -> None:
        """sort parameter is accepted without error."""
        url = reverse("orders:dashboard_contact_partial")
        response = self.client.get(url, {"sort": "date"})
        self.assertEqual(response.status_code, 200)
        # Invalid sort key also doesn't crash
        response = self.client.get(url, {"sort": "bogus"})
        self.assertEqual(response.status_code, 200)


class ActionRequiredTypeFilterTests(DashboardApiTestBase):
    """Tests for the action-required type filter and sort."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("orders:dashboard_action_required_partial")

        # Inplannen: delivery without production_date
        self.order_schedule = self._create_order(
            fulfilment_type="delivery",
            production_date=None,
            is_seen=True,
            pickup_date=timezone.localdate() + timedelta(days=5),
        )
        # Betaling open: failed payment
        self.order_payment = self._create_order(
            is_seen=True,
            pickup_date=timezone.localdate() + timedelta(days=1),
        )
        Payment.objects.create(
            order=self.order_payment,
            mollie_payment_id="tr_test_failed",
            status="failed",
            amount=self.order_payment.total,
        )
        # Factuur open: invoice_status=open
        self.order_invoice = self._create_order(
            is_seen=True,
            invoice_status="open",
            pickup_date=timezone.localdate() + timedelta(days=3),
        )

    def _count_data_badges(self, content: str, badge: str) -> int:
        """Count occurrences of data-badge="<badge>" in HTML content."""
        return content.count(f'data-badge="{badge}"')

    def test_action_required_type_all(self) -> None:
        """type=all (or no param) returns all action items."""
        response = self.client.get(self.url)
        content = response.content.decode()
        self.assertGreater(self._count_data_badges(content, "Inplannen"), 0)
        self.assertGreater(self._count_data_badges(content, "Betaling open"), 0)
        self.assertGreater(self._count_data_badges(content, "Factuur open"), 0)

        response_all = self.client.get(self.url, {"type": "all"})
        content_all = response_all.content.decode()
        self.assertGreater(self._count_data_badges(content_all, "Inplannen"), 0)
        self.assertGreater(self._count_data_badges(content_all, "Betaling open"), 0)
        self.assertGreater(self._count_data_badges(content_all, "Factuur open"), 0)

    def test_action_required_type_inplannen(self) -> None:
        """type=inplannen filters to delivery orders without production_date."""
        response = self.client.get(self.url, {"type": "inplannen"})
        content = response.content.decode()
        self.assertGreater(self._count_data_badges(content, "Inplannen"), 0)
        self.assertEqual(self._count_data_badges(content, "Betaling open"), 0)
        self.assertEqual(self._count_data_badges(content, "Factuur open"), 0)

    def test_action_required_type_betaling(self) -> None:
        """type=betaling filters to orders with failed/expired payments."""
        response = self.client.get(self.url, {"type": "betaling"})
        content = response.content.decode()
        self.assertGreater(self._count_data_badges(content, "Betaling open"), 0)
        self.assertEqual(self._count_data_badges(content, "Inplannen"), 0)
        self.assertEqual(self._count_data_badges(content, "Factuur open"), 0)

    def test_action_required_type_factuur(self) -> None:
        """type=factuur filters to orders with open invoices."""
        response = self.client.get(self.url, {"type": "factuur"})
        content = response.content.decode()
        self.assertGreater(self._count_data_badges(content, "Factuur open"), 0)
        self.assertEqual(self._count_data_badges(content, "Inplannen"), 0)
        self.assertEqual(self._count_data_badges(content, "Betaling open"), 0)

    def test_action_required_default_sort_date_asc(self) -> None:
        """Default sort is pickup date ascending (oldest first)."""
        response = self.client.get(self.url)
        content = response.content.decode()
        # Use data-order-id for reliable position matching
        marker_payment = f'data-order-id="{self.order_payment.pk}"'
        marker_invoice = f'data-order-id="{self.order_invoice.pk}"'
        marker_schedule = f'data-order-id="{self.order_schedule.pk}"'
        # order_payment (pickup +1d) < order_invoice (+3d) < order_schedule (+5d)
        pos_payment = content.find(marker_payment)
        pos_invoice = content.find(marker_invoice)
        pos_schedule = content.find(marker_schedule)
        self.assertGreater(pos_payment, -1)
        self.assertGreater(pos_invoice, -1)
        self.assertGreater(pos_schedule, -1)
        self.assertLess(pos_payment, pos_invoice)
        self.assertLess(pos_invoice, pos_schedule)

    def test_action_required_sort_whitelist(self) -> None:
        """Invalid sort key falls back to default sort."""
        response = self.client.get(self.url, {"sort": "bogus"})
        self.assertEqual(response.status_code, 200)
        # Should still return items (not crash)
        content = response.content.decode()
        self.assertIn("Inplannen", content)


class SectionIsolationTests(DashboardApiTestBase):
    """Test that section endpoints are independent."""

    def test_sections_independent(self) -> None:
        """Filtering new-orders does not affect action-required response."""
        # Create data for both sections
        self._create_order(is_seen=False)  # new order
        self._create_order(
            fulfilment_type="delivery",
            production_date=None,
            is_seen=True,
        )  # action item

        url_new = reverse("orders:dashboard_new_orders_partial")
        url_action = reverse("orders:dashboard_action_required_partial")

        # Fetch action-required without any filter
        resp_action_before = self.client.get(url_action)
        content_before = resp_action_before.content.decode()

        # Fetch new-orders with a restrictive filter
        self.client.get(url_new, {"period": "today", "opm": "1"})

        # Action-required should return the same result
        resp_action_after = self.client.get(url_action)
        content_after = resp_action_after.content.decode()

        self.assertEqual(content_before, content_after)
