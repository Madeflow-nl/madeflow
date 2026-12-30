"""Tenant isolation tests for Order views — URL manipulation must return 404."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory


class _OrderViewTenantBase(TestCase):
    """Shared setup: two tenants, an order per tenant, client logged in as tenant_a."""

    def setUp(self) -> None:
        super().setUp()
        # tenant_a is the default (pk=1) — middleware resolves to this one
        self.tenant_a = Tenant.objects.get(pk=1)
        self.tenant_b = Tenant.objects.create(name="Bakkerij B", slug="bakkerij-b", domain="")

        retail_a = PriceCategory.objects.get_or_create(
            tenant=self.tenant_a,
            slug="retail",
            defaults={"name": "Retail A", "is_active": True},
        )[0]
        retail_b = PriceCategory.objects.create(
            tenant=self.tenant_b, name="Retail B", slug="retail", is_active=True
        )

        self.customer_a = Customer.objects.create(
            tenant=self.tenant_a, name="Klant A", price_category=retail_a
        )
        customer_b = Customer.objects.create(
            tenant=self.tenant_b, name="Klant B", price_category=retail_b
        )

        location_a = PickupLocation.objects.create(
            tenant=self.tenant_a, name="Winkel A", type="shop", is_active=True
        )
        location_b = PickupLocation.objects.create(
            tenant=self.tenant_b, name="Winkel B", type="shop", is_active=True
        )

        self.order_a = Order.objects.create(
            tenant=self.tenant_a,
            customer=self.customer_a,
            pickup_date=date.today(),
            pickup_location=location_a,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        self.order_b = Order.objects.create(
            tenant=self.tenant_b,
            customer=customer_b,
            pickup_date=date.today(),
            pickup_location=location_b,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("20.00"),
        )

        self.user = User.objects.create_user(
            username="baker", password="testpass123", is_staff=True
        )
        self.client = Client()
        TenantStaff.objects.create(
            user=self.user, tenant=self.tenant_a, role=TenantStaff.ROLE_OWNER
        )
        self.client.login(username="baker", password="testpass123")


class OrderDetailTenantTest(_OrderViewTenantBase):
    """Order detail returns 404 for another tenant's order."""

    def test_own_order_returns_200(self) -> None:
        url = reverse("orders:detail", kwargs={"order_id": self.order_a.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_other_tenant_order_returns_404(self) -> None:
        url = reverse("orders:detail", kwargs={"order_id": self.order_b.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)


class OrderQuickviewTenantTest(_OrderViewTenantBase):
    """Quickview returns 404 for another tenant's order."""

    def test_own_order_returns_200(self) -> None:
        url = reverse("orders:order_quickview", kwargs={"pk": self.order_a.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_other_tenant_order_returns_404(self) -> None:
        url = reverse("orders:order_quickview", kwargs={"pk": self.order_b.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)


class OrderStatusUpdateTenantTest(_OrderViewTenantBase):
    """Status update returns 404 for another tenant's order."""

    def test_other_tenant_order_returns_404(self) -> None:
        url = reverse("orders:update_status", kwargs={"order_id": self.order_b.pk})
        response = self.client.post(url, {"new_status": "ready_pickup"})
        self.assertEqual(response.status_code, 404)


class OrderListApiTenantTest(_OrderViewTenantBase):
    """Order list API only returns own tenant's orders."""

    def test_list_excludes_other_tenant(self) -> None:
        url = reverse("orders:api_list")
        response = self.client.get(url, {"show_all": "true"})
        data = json.loads(response.content)
        order_ids = [item["id"] for item in data["items"]]
        self.assertIn(self.order_a.pk, order_ids)
        self.assertNotIn(self.order_b.pk, order_ids)


class OpenstaandeRekeningenTenantTest(_OrderViewTenantBase):
    """Openstaande rekeningen only shows own tenant's orders."""

    def setUp(self) -> None:
        super().setUp()
        # Make order_a an on_account order
        self.order_a.payment_method = "on_account"
        self.order_a.save(update_fields=["payment_method"])
        # Make order_b an on_account order
        self.order_b.payment_method = "on_account"
        self.order_b.save(update_fields=["payment_method"])

    def test_redirect_to_facturen(self) -> None:
        url = reverse("orders:openstaande_rekeningen")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], "/orders/facturen/?tab=open")


class BulkStatusUpdateTenantTest(_OrderViewTenantBase):
    """Bulk status update ignores other tenant's orders."""

    def test_bulk_ignores_other_tenant_orders(self) -> None:
        url = reverse("orders:bulk_update_status")
        response = self.client.post(
            url,
            {
                "order_ids": [str(self.order_b.pk)],
                "new_status": "ready_pickup",
            },
        )
        # order_b is filtered out by for_tenant, so no valid orders found
        self.order_b.refresh_from_db()
        self.assertEqual(self.order_b.status, "processing")
