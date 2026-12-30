"""Tests that unique constraints on invoice_number, order_number and customer email are tenant-scoped."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from core.models import Tenant
from core.test_mixins import TenantIsolationTestMixin
from customers.models import Customer
from orders.models import Invoice, Order
from products.models import PriceCategory


class TenantUniqueConstraintBase(TenantIsolationTestMixin, TestCase):
    """Shared setup: two tenants with required PriceCategory."""

    def setUp(self) -> None:
        super().setUp()
        self.retail_a = PriceCategory.objects.create(
            tenant=self.tenant_a, name="Retail", slug="retail", display_incl_vat=True
        )
        self.retail_b = PriceCategory.objects.create(
            tenant=self.tenant_b, name="Retail", slug="retail", display_incl_vat=True
        )


class InvoiceNumberTenantScopedTest(TenantUniqueConstraintBase):
    """Invoice.invoice_number must be unique per tenant, not globally."""

    def _make_invoice(self, tenant: Tenant, invoice_number: str) -> Invoice:
        return Invoice.objects.create(
            tenant=tenant,
            invoice_number=invoice_number,
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )

    def test_same_invoice_number_different_tenants(self) -> None:
        """Two tenants can use the same invoice number."""
        self._make_invoice(self.tenant_a, "FAC-2026-0001")
        self._make_invoice(self.tenant_b, "FAC-2026-0001")

    def test_duplicate_invoice_number_same_tenant_blocked(self) -> None:
        """Duplicate invoice numbers within one tenant are still blocked."""
        self._make_invoice(self.tenant_a, "FAC-2026-0001")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._make_invoice(self.tenant_a, "FAC-2026-0001")


class OrderNumberTenantScopedTest(TenantUniqueConstraintBase):
    """Order.order_number must be unique per tenant, not globally."""

    def _make_order(self, tenant: Tenant, order_number: str) -> Order:
        retail = self.retail_a if tenant == self.tenant_a else self.retail_b
        customer = Customer.objects.create(tenant=tenant, name="Test Klant", price_category=retail)
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            order_number=order_number,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

    def test_same_order_number_different_tenants(self) -> None:
        """Two tenants can use the same order number."""
        self._make_order(self.tenant_a, "BAK-2026-0001")
        self._make_order(self.tenant_b, "BAK-2026-0001")

    def test_duplicate_order_number_same_tenant_blocked(self) -> None:
        """Duplicate order numbers within one tenant are still blocked."""
        self._make_order(self.tenant_a, "BAK-2026-0001")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._make_order(self.tenant_a, "BAK-2026-0001")


class CustomerEmailTenantScopedTest(TenantUniqueConstraintBase):
    """Customer.email must be unique per tenant (case-insensitive), not globally."""

    def test_same_email_different_tenants(self) -> None:
        """Two tenants can have a customer with the same email."""
        Customer.objects.create(
            tenant=self.tenant_a, name="Jan", email="jan@example.com", price_category=self.retail_a
        )
        Customer.objects.create(
            tenant=self.tenant_b, name="Jan", email="jan@example.com", price_category=self.retail_b
        )

    def test_duplicate_email_same_tenant_blocked(self) -> None:
        """Duplicate emails within one tenant are blocked."""
        Customer.objects.create(
            tenant=self.tenant_a, name="Jan", email="jan@example.com", price_category=self.retail_a
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Customer.objects.create(
                    tenant=self.tenant_a,
                    name="Jan Dup",
                    email="jan@example.com",
                    price_category=self.retail_a,
                )

    def test_case_insensitive_duplicate_blocked(self) -> None:
        """Email uniqueness is case-insensitive within a tenant."""
        Customer.objects.create(
            tenant=self.tenant_a, name="Jan", email="Jan@Example.COM", price_category=self.retail_a
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Customer.objects.create(
                    tenant=self.tenant_a,
                    name="Jan Dup",
                    email="jan@example.com",
                    price_category=self.retail_a,
                )

    def test_empty_email_allowed_multiple(self) -> None:
        """Multiple customers with empty email are allowed (condition: email > '')."""
        Customer.objects.create(
            tenant=self.tenant_a, name="Klant 1", email="", price_category=self.retail_a
        )
        Customer.objects.create(
            tenant=self.tenant_a, name="Klant 2", email="", price_category=self.retail_a
        )
