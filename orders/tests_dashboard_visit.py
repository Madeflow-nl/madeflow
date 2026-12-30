"""Tests for DashboardVisit model and 'since last visit' filter."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import DashboardVisit, Order, PickupLocation
from orders.services.dashboard_service import get_and_update_last_visit


class DashboardVisitModelTests(TestCase):
    """Tests for DashboardVisit model CRUD."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.tenant = Tenant.load()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)

    def test_create(self) -> None:
        """Can create a DashboardVisit record."""
        now = timezone.now()
        visit = DashboardVisit.objects.create(
            user=self.user,
            tenant=self.tenant,
            visited_at=now,
        )
        self.assertEqual(visit.user, self.user)
        self.assertEqual(visit.visited_at, now)

    def test_one_to_one(self) -> None:
        """Only one DashboardVisit per user."""
        now = timezone.now()
        DashboardVisit.objects.create(user=self.user, tenant=self.tenant, visited_at=now)
        with self.assertRaises(IntegrityError):
            DashboardVisit.objects.create(user=self.user, tenant=self.tenant, visited_at=now)

    def test_update(self) -> None:
        """Can update visited_at."""
        old = timezone.now() - timedelta(hours=2)
        visit = DashboardVisit.objects.create(user=self.user, tenant=self.tenant, visited_at=old)
        new = timezone.now()
        visit.visited_at = new
        visit.save(update_fields=["visited_at", "updated_at"])
        visit.refresh_from_db()
        self.assertEqual(visit.visited_at, new)


class GetAndUpdateLastVisitTests(TestCase):
    """Tests for the get_and_update_last_visit service function."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.tenant = Tenant.load()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)

    def test_first_visit_returns_none(self) -> None:
        """First ever visit returns None."""
        result = get_and_update_last_visit(self.user, self.tenant)
        self.assertIsNone(result)

    def test_first_visit_creates_record(self) -> None:
        """First visit creates a DashboardVisit record."""
        get_and_update_last_visit(self.user, self.tenant)
        self.assertTrue(DashboardVisit.objects.filter(user=self.user).exists())

    def test_second_visit_returns_previous_timestamp(self) -> None:
        """Second visit returns the timestamp of the first visit."""
        get_and_update_last_visit(self.user, self.tenant)
        first_visit = DashboardVisit.objects.get(user=self.user).visited_at

        result = get_and_update_last_visit(self.user, self.tenant)
        self.assertEqual(result, first_visit)

    def test_updates_visited_at(self) -> None:
        """Service updates visited_at to now."""
        get_and_update_last_visit(self.user, self.tenant)
        first = DashboardVisit.objects.get(user=self.user).visited_at

        get_and_update_last_visit(self.user, self.tenant)
        second = DashboardVisit.objects.get(user=self.user).visited_at

        self.assertGreater(second, first)

    def test_multi_user_isolation(self) -> None:
        """User A's visit does not affect user B."""
        user_b = User.objects.create_user(username="baker_b", password="testpass123")

        get_and_update_last_visit(self.user, self.tenant)
        result_b = get_and_update_last_visit(user_b, self.tenant)
        self.assertIsNone(result_b)


class LastVisitFilterTests(TestCase):
    """Tests for ?period=last_visit on AJAX endpoints."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="test@example.com"
        )
        self.location = PickupLocation.objects.create(
            name="Amsterdam", is_active=True, tenant=self.tenant
        )

    def _create_order(self, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "pickup_location": self.location,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "total": Decimal("25.00"),
            "is_seen": False,
            "fulfilment_type": "pickup",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def test_last_visit_filters_correctly(self) -> None:
        """?period=last_visit only shows orders created after last_visit timestamp."""
        two_hours_ago = timezone.now() - timedelta(hours=2)
        one_hour_ago = timezone.now() - timedelta(hours=1)

        # Order created 2 hours ago (before last visit)
        self._create_order(order_date=two_hours_ago)
        # Order created just now (after last visit)
        self._create_order(order_date=timezone.now())

        url = reverse("orders:dashboard_new_orders_partial")
        response = self.client.get(
            url,
            {
                "period": "last_visit",
                "last_visit": one_hour_ago.isoformat(),
            },
        )
        content = response.content.decode()
        self.assertIn('data-count="1"', content)

    def test_last_visit_without_timestamp_shows_all(self) -> None:
        """?period=last_visit without last_visit param shows all orders."""
        self._create_order()
        self._create_order()

        url = reverse("orders:dashboard_new_orders_partial")
        response = self.client.get(url, {"period": "last_visit"})
        content = response.content.decode()
        self.assertIn('data-count="2"', content)

    def test_dashboard_view_sets_last_visit_at(self) -> None:
        """Dashboard view passes last_visit_at to template context."""
        url = reverse("orders:dashboard")
        # First visit
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        # last_visit_at should be empty on first visit
        self.assertEqual(response.context["last_visit_at"], "")

        # Second visit should have a timestamp
        response = self.client.get(url)
        self.assertNotEqual(response.context["last_visit_at"], "")
