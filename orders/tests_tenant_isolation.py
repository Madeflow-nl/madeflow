"""Tests for cross-tenant isolation on tracking token lookups."""

from __future__ import annotations

import uuid
from decimal import Decimal

from django.test import override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order


@override_settings(ALLOWED_HOSTS=["*"])
class TrackingTokenTenantIsolationTests(TwoTenantTestCase):
    """Verify tracking token lookups are scoped to the requesting tenant."""

    def setUp(self) -> None:
        super().setUp()

        # Order on own tenant
        self.own_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="OWN-001",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            status="confirmed",
        )
        self.own_token = str(uuid.uuid4())
        self.own_order.tracking_token = uuid.UUID(self.own_token)
        self.own_order.save(update_fields=["tracking_token"])

        # Order on OTHER tenant
        self.other_order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            order_number="OTHER-001",
            order_date=timezone.now(),
            total=Decimal("20.00"),
            total_tax=Decimal("1.80"),
            status="confirmed",
        )
        self.other_token = str(uuid.uuid4())
        self.other_order.tracking_token = uuid.UUID(self.other_token)
        self.other_order.save(update_fields=["tracking_token"])

    # -- Model method --

    def test_get_by_tracking_token_own_tenant(self) -> None:
        order = Order.get_by_tracking_token(self.own_token, tenant=self.tenant)
        self.assertEqual(order, self.own_order)

    def test_get_by_tracking_token_cross_tenant_blocked(self) -> None:
        order = Order.get_by_tracking_token(self.other_token, tenant=self.tenant)
        self.assertIsNone(order)

    def test_get_by_tracking_token_own_tenant_other_token_blocked(self) -> None:
        """Looking up another tenant's token with own tenant returns None."""
        order = Order.get_by_tracking_token(self.other_token, tenant=self.tenant)
        self.assertIsNone(order)

    # -- Shop views --

    def test_order_status_cross_tenant_404(self) -> None:
        resp = self.client.get(
            f"/bestelling/{self.other_token}/",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(resp.status_code, 404)

    def test_order_status_own_tenant_200(self) -> None:
        resp = self.client.get(
            f"/bestelling/{self.own_token}/",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(resp.status_code, 200)

    def test_confirmation_cross_tenant_404(self) -> None:
        resp = self.client.get(
            f"/bevestiging/{self.other_token}/",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(resp.status_code, 404)

    def test_ical_cross_tenant_404(self) -> None:
        resp = self.client.get(
            f"/bevestiging/{self.other_token}/agenda.ics",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(resp.status_code, 404)
