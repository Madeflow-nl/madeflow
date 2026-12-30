"""Tests for order backoffice views."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order


class OrderListViewTests(MadeFlowTestCase):
    def test_list_loads(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get("/orders/")
        self.assertEqual(resp.status_code, 200)

    def test_list_requires_login(self) -> None:
        self.client.logout()
        resp = self.client.get("/orders/")
        self.assertEqual(resp.status_code, 302)


class OrderDetailViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="TEST-001",
            order_date=timezone.now(),
            total=Decimal("25.00"),
            total_tax=Decimal("2.25"),
            status="confirmed",
        )

    def test_detail_loads(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/orders/{self.order.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "TEST-001")

    def test_detail_other_tenant_404(self) -> None:
        """Cannot view an order from another tenant by guessing pk."""
        from core.models import Tenant
        from customers.models import Customer

        other = Tenant.objects.create(name="Ander", slug="ander3")
        from products.models import PriceCategory

        PriceCategory.objects.get_or_create(
            tenant=other, slug="retail", defaults={"name": "Retail", "display_incl_vat": True}
        )
        other_cust = Customer.objects.create(tenant=other, name="X", email="x@x.nl")
        other_order = Order.objects.create(
            tenant=other,
            customer=other_cust,
            order_number="OTHER-001",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/orders/{other_order.pk}/")
        self.assertEqual(resp.status_code, 404)


class DashboardViewTests(MadeFlowTestCase):
    def test_dashboard_loads(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get("/orders/dashboard/")
        self.assertEqual(resp.status_code, 200)

    def test_dashboard_requires_login(self) -> None:
        self.client.logout()
        resp = self.client.get("/orders/dashboard/")
        self.assertEqual(resp.status_code, 302)
