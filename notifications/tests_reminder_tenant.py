"""Tenant isolation tests for send_order_reminders and send_baking_reminders."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from typing import Any

from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import PriceCategory, Product


class _TwoTenantReminderBase(TestCase):
    """Shared setup: two tenants each with a customer, location, and product."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant_a = Tenant.objects.get(pk=1)
        self.tenant_a.domain = "bakkerij-a.nl"
        self.tenant_a.notification_email = "info@bakkerij-a.example"
        self.tenant_a.save()

        self.tenant_b = Tenant.objects.create(
            name="Bakkerij B",
            slug="bakkerij-b",
            domain="bakkerij-b.nl",
            notification_email="info@bakkerij-b.example",
        )

        PriceCategory.objects.create(
            tenant=self.tenant_b,
            name="Retail",
            slug="retail",
        )

        BrandKit.objects.get_or_create(
            tenant=self.tenant_a,
            defaults={"color_accent": "#000000"},
        )
        BrandKit.objects.get_or_create(
            tenant=self.tenant_b,
            defaults={"color_accent": "#000000"},
        )

        self.customer_a = Customer.objects.create(
            tenant=self.tenant_a, name="Klant A", email="a@example.com"
        )
        self.customer_b = Customer.objects.create(
            tenant=self.tenant_b, name="Klant B", email="b@example.com"
        )

        self.location_a = PickupLocation.objects.create(
            tenant=self.tenant_a, name="Winkel A", type="shop", is_active=True
        )
        self.location_b = PickupLocation.objects.create(
            tenant=self.tenant_b, name="Winkel B", type="shop", is_active=True
        )

        self.product_a = Product.objects.create(
            tenant=self.tenant_a, name="Brood A", sku="BRA-001", is_active=True
        )
        self.product_b = Product.objects.create(
            tenant=self.tenant_b, name="Brood B", sku="BRB-001", is_active=True
        )

        self.now = timezone.now()

    def _create_order(self, tenant: Tenant, **kwargs: Any) -> Order:
        """Create an order for the given tenant."""
        is_a = tenant == self.tenant_a
        defaults: dict[str, Any] = {
            "tenant": tenant,
            "customer": self.customer_a if is_a else self.customer_b,
            "pickup_location": self.location_a if is_a else self.location_b,
            "pickup_date": (self.now + timedelta(days=3)).date(),
            "status": "pending",
            "order_date": self.now,
            "total": Decimal("10.00"),
            "fulfilment_type": "pickup",
        }
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)
        OrderLine.objects.create(
            order=order,
            product=self.product_a if is_a else self.product_b,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )
        return order


class OrderReminderTenantTest(_TwoTenantReminderBase):
    """send_order_reminders processes both tenants, scoped per tenant."""

    def test_checkout_reminder_both_tenants(self) -> None:
        """Checkout reminders are sent for orders from both tenants."""
        two_hours_ago = self.now - timedelta(hours=2)

        order_a = self._create_order(self.tenant_a)
        order_b = self._create_order(self.tenant_b)

        # Backdate created_at to trigger 1h checkout reminder
        Order.objects.filter(pk__in=[order_a.pk, order_b.pk]).update(
            created_at=two_hours_ago,
        )

        call_command("send_order_reminders", stdout=StringIO())

        self.assertEqual(len(mail.outbox), 2)
        recipients = {m.to[0] for m in mail.outbox}
        self.assertIn("a@example.com", recipients)
        self.assertIn("b@example.com", recipients)

    def test_checkout_reminder_tenant_isolated(self) -> None:
        """Only eligible orders per tenant are selected, not cross-tenant."""
        two_hours_ago = self.now - timedelta(hours=2)

        # Tenant A: eligible (old pending order)
        order_a = self._create_order(self.tenant_a)
        Order.objects.filter(pk=order_a.pk).update(created_at=two_hours_ago)

        # Tenant B: NOT eligible (recent order, within 1h window)
        self._create_order(self.tenant_b)

        call_command("send_order_reminders", stdout=StringIO())

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["a@example.com"])

    def test_dry_run_shows_output(self) -> None:
        """Dry run lists orders without sending emails."""
        two_hours_ago = self.now - timedelta(hours=2)
        order_a = self._create_order(self.tenant_a)
        Order.objects.filter(pk=order_a.pk).update(created_at=two_hours_ago)

        out = StringIO()
        call_command("send_order_reminders", "--dry-run", stdout=out)

        self.assertEqual(len(mail.outbox), 0)
        self.assertIn("DRY RUN", out.getvalue())


class BakingReminderTenantTest(_TwoTenantReminderBase):
    """send_baking_reminders processes both tenants, scoped per tenant."""

    def test_baking_reminder_both_tenants(self) -> None:
        """Baking reminders are sent for orders from both tenants."""
        tomorrow = (self.now + timedelta(days=1)).date()

        self._create_order(self.tenant_a, status="processing", pickup_date=tomorrow)
        self._create_order(self.tenant_b, status="processing", pickup_date=tomorrow)

        call_command("send_baking_reminders", stdout=StringIO())

        self.assertEqual(len(mail.outbox), 2)
        recipients = {m.to[0] for m in mail.outbox}
        self.assertIn("a@example.com", recipients)
        self.assertIn("b@example.com", recipients)

    def test_baking_reminder_tenant_isolated(self) -> None:
        """Only orders from the correct tenant are selected."""
        tomorrow = (self.now + timedelta(days=1)).date()
        next_week = (self.now + timedelta(days=7)).date()

        # Tenant A: eligible (pickup tomorrow)
        self._create_order(self.tenant_a, status="processing", pickup_date=tomorrow)
        # Tenant B: NOT eligible (pickup next week)
        self._create_order(self.tenant_b, status="processing", pickup_date=next_week)

        call_command("send_baking_reminders", stdout=StringIO())

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["a@example.com"])

    def test_dry_run_shows_output(self) -> None:
        """Dry run lists orders without sending emails."""
        tomorrow = (self.now + timedelta(days=1)).date()
        self._create_order(self.tenant_a, status="processing", pickup_date=tomorrow)

        out = StringIO()
        call_command("send_baking_reminders", "--dry-run", stdout=out)

        self.assertEqual(len(mail.outbox), 0)
        self.assertIn("DRY RUN", out.getvalue())
