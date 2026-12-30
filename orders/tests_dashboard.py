"""Tests for dashboard view, context, and routing."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from orders.views.dashboard import get_dashboard_context
from products.models import Product


class DashboardTestBase(TestCase):
    """Shared setup for dashboard tests."""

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
            name="Test Location", is_active=True, tenant=self.tenant
        )
        self.product = Product.objects.create(
            name="Test Product",
            is_active=True,
            tenant=self.tenant,
        )

    def _create_order(self, **kwargs: Any) -> Order:
        """Helper to create an order with sensible defaults."""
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

    def _create_order_line(self, order: Order, quantity: int = 1) -> OrderLine:
        """Helper to create an order line."""
        return OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=quantity,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00") * quantity,
        )


class DashboardViewTests(DashboardTestBase):
    """Tests for dashboard view HTTP responses and context."""

    def test_dashboard_returns_200(self) -> None:
        """GET /orders/dashboard/ retourneert 200."""
        response = self.client.get(reverse("orders:dashboard"))
        self.assertEqual(response.status_code, 200)

    def test_dashboard_requires_login(self) -> None:
        """Ongeauthenticeerd -> redirect naar login."""
        self.client.logout()
        response = self.client.get(reverse("orders:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)  # type: ignore[attr-defined]

    def test_context_contains_all_tile_keys(self) -> None:
        """Context bevat revenue, outstanding, orders, products keys."""
        response = self.client.get(reverse("orders:dashboard"))
        context = response.context
        tile_keys = [
            "revenue_this_week",
            "revenue_last_week",
            "outstanding_amount",
            "outstanding_invoices",
            "outstanding_overdue",
            "outstanding_oldest_days",
            "orders_this_week",
            "orders_last_week",
            "orders_diff",
            "orders_today",
            "orders_tomorrow",
            "products_today",
            "products_tomorrow",
        ]
        for key in tile_keys:
            self.assertIn(key, context, f"Missing context key: {key}")

    def test_context_contains_all_section_keys(self) -> None:
        """Context bevat new_orders, action_items, messages_count."""
        response = self.client.get(reverse("orders:dashboard"))
        context = response.context
        section_keys = [
            "new_orders",
            "new_orders_count",
            "new_orders_with_remark",
            "action_items",
            "action_schedule_count",
            "action_payment_count",
            "action_invoice_count",
            "messages_count",
        ]
        for key in section_keys:
            self.assertIn(key, context, f"Missing context key: {key}")

    def test_new_orders_only_unseen(self) -> None:
        """new_orders bevat alleen orders met is_seen=False."""
        seen_order = self._create_order(is_seen=True)
        unseen_order = self._create_order(is_seen=False)

        context = get_dashboard_context(self.tenant)
        new_order_ids = [o.pk for o in context["new_orders"]]

        self.assertIn(unseen_order.pk, new_order_ids)
        self.assertNotIn(seen_order.pk, new_order_ids)
        self.assertEqual(context["new_orders_count"], 1)

    def test_action_items_exclude_new_orders(self) -> None:
        """action_items bevat alleen inplannen/betaling/factuur, geen nieuwe."""
        # New order (unseen) - should NOT be in action_items
        self._create_order(is_seen=False)

        # Action item: delivery without production_date
        self._create_order(
            is_seen=True,
            fulfilment_type="delivery",
            production_date=None,
        )

        # Action item: open invoice
        self._create_order(is_seen=True, invoice_status="open")

        context = get_dashboard_context(self.tenant)

        # Check action_items doesn't have "Nieuw"
        badge_texts = [item.badge_text for item in context["action_items"]]
        self.assertNotIn("Nieuw", badge_texts)
        self.assertIn("Inplannen", badge_texts)
        self.assertIn("Factuur open", badge_texts)

    def test_revenue_calculation(self) -> None:
        """revenue_this_week telt alleen processing orders van deze week."""
        today = timezone.localdate()
        this_week_start = today - timedelta(days=today.weekday())

        # Processing order this week
        self._create_order(
            status="processing",
            order_date=timezone.now(),
            total=Decimal("100.00"),
        )

        # Completed order this week (should not count)
        self._create_order(
            status="completed",
            order_date=timezone.now(),
            total=Decimal("50.00"),
        )

        # Processing order last week (should not count)
        last_week = timezone.now() - timedelta(days=7)
        self._create_order(
            status="processing",
            order_date=last_week,
            total=Decimal("75.00"),
        )

        context = get_dashboard_context(self.tenant)
        self.assertEqual(context["revenue_this_week"], Decimal("100.00"))

    def test_outstanding_calculation(self) -> None:
        """outstanding_amount telt onbetaalde facturen, creditfacturen niet."""
        from orders.models import Invoice

        today = timezone.localdate()
        # Unpaid invoice
        inv1 = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-DASH-0001",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("0"),
            total_incl_vat=Decimal("100.00"),
            is_paid=False,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )
        # Unpaid credit note (-25)
        inv2 = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-DASH-0002",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("-25.00"),
            total_vat=Decimal("0"),
            total_incl_vat=Decimal("-25.00"),
            is_paid=False,
            is_credit_note=True,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )

        context = get_dashboard_context(self.tenant)
        # Creditfactuur = geld terug, geen verrekening: de klant betaalt de 100 gewoon.
        self.assertEqual(context["outstanding_amount"], Decimal("100.00"))
        self.assertEqual(context["outstanding_invoices"], 1)

    @patch("django.utils.timezone.localdate")
    def test_outstanding_oldest_days(self, mock_localdate: Any) -> None:
        """outstanding_oldest_days berekent dagen correct."""
        from datetime import date

        from orders.models import Invoice

        fixed_today = date(2025, 3, 15)
        mock_localdate.return_value = fixed_today
        Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-DASH-OLD",
            invoice_date=fixed_today - timedelta(days=5),
            due_date=fixed_today + timedelta(days=25),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("0"),
            total_incl_vat=Decimal("50.00"),
            is_paid=False,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )

        context = get_dashboard_context(self.tenant)
        self.assertEqual(context["outstanding_oldest_days"], 5)

    def test_outstanding_oldest_days_none_when_nothing_outstanding(self) -> None:
        """outstanding_oldest_days is None als er niks openstaat."""
        # Create a normal order without outstanding status
        self._create_order()

        context = get_dashboard_context(self.tenant)
        self.assertIsNone(context["outstanding_oldest_days"])

    def test_products_today_count(self) -> None:
        """products_today telt OrderLine quantities voor vandaag."""
        today = timezone.localdate()
        order = self._create_order(
            pickup_date=today,
            status="processing",
        )
        self._create_order_line(order, quantity=5)
        self._create_order_line(order, quantity=3)

        context = get_dashboard_context(self.tenant)
        self.assertEqual(context["products_today"], 8)

    def test_products_tomorrow_count(self) -> None:
        """products_tomorrow telt OrderLine quantities voor morgen."""
        tomorrow = timezone.localdate() + timedelta(days=1)
        order = self._create_order(
            pickup_date=tomorrow,
            status="processing",
        )
        self._create_order_line(order, quantity=10)

        context = get_dashboard_context(self.tenant)
        self.assertEqual(context["products_tomorrow"], 10)

    def test_remark_count(self) -> None:
        """new_orders_with_remark telt orders met non-empty notes."""
        # Order with remark
        self._create_order(is_seen=False, notes="Dit is een opmerking")

        # Order without remark
        self._create_order(is_seen=False, notes="")

        # Order with whitespace-only notes (should not count)
        self._create_order(is_seen=False, notes="   ")

        context = get_dashboard_context(self.tenant)
        self.assertEqual(context["new_orders_count"], 3)
        self.assertEqual(context["new_orders_with_remark"], 1)

    def test_empty_state(self) -> None:
        """Geen orders -> alle counts 0, lege querysets."""
        context = get_dashboard_context(self.tenant)

        self.assertEqual(context["new_orders_count"], 0)
        self.assertEqual(context["new_orders_with_remark"], 0)
        self.assertEqual(len(context["action_items"]), 0)
        self.assertEqual(context["orders_today"], 0)
        self.assertEqual(context["orders_tomorrow"], 0)
        self.assertEqual(context["products_today"], 0)
        self.assertEqual(context["products_tomorrow"], 0)
        self.assertEqual(context["revenue_this_week"], Decimal("0.00"))
        self.assertEqual(context["outstanding_amount"], Decimal("0.00"))


class DashboardRoutingTests(DashboardTestBase):
    """Tests for dashboard URL routing."""

    def test_login_redirects_to_orders(self) -> None:
        """Na login land je op /orders/."""
        self.client.logout()
        response = self.client.post(
            "/login/",
            {"username": "baker", "password": "testpass123"},
            follow=False,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/orders/")  # type: ignore[attr-defined]
