"""Tests for the tenant_health_check management command."""

from __future__ import annotations

from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from core.models import Tenant
from customers.models import Customer
from orders.models import PickupLocation
from products.models import PriceCategory, Product, ProductPrice


class TenantHealthCheckCleanTest(TestCase):
    """Command exits 0 when all data is consistent."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.create(name="Bakkerij", slug="bakkerij", domain="")
        self.category = PriceCategory.objects.create(
            tenant=self.tenant, name="Retail", slug="retail"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            price_category=self.category,
        )
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def test_clean_data_exits_zero(self) -> None:
        out = StringIO()
        result = call_command("tenant_health_check", stdout=out, stderr=StringIO())
        self.assertIn("ALL OK", out.getvalue())


class TenantHealthCheckCrossTenantTest(TestCase):
    """Command exits 1 when cross-tenant references exist."""

    def setUp(self) -> None:
        self.tenant_a = Tenant.objects.create(name="A", slug="a", domain="")
        self.tenant_b = Tenant.objects.create(name="B", slug="b", domain="")
        self.cat_a = PriceCategory.objects.create(
            tenant=self.tenant_a, name="Retail", slug="retail"
        )
        self.cat_b = PriceCategory.objects.create(
            tenant=self.tenant_b, name="Retail", slug="retail-b"
        )

    def test_cross_tenant_customer_price_category_exits_one(self) -> None:
        """Customer with price_category from different tenant triggers exit 1."""
        Customer.objects.create(
            tenant=self.tenant_a,
            name="Orphan",
            price_category=self.cat_b,  # wrong tenant!
        )
        out, err = StringIO(), StringIO()
        with self.assertRaises(SystemExit) as ctx:
            call_command("tenant_health_check", stdout=out, stderr=err)
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("PROBLEM", err.getvalue())

    def test_cross_tenant_product_price_exits_one(self) -> None:
        """ProductPrice with product and category from different tenants triggers exit 1."""
        product_a = Product.objects.create(tenant=self.tenant_a, name="Brood", sku="B001")
        ProductPrice.objects.create(
            product=product_a,
            category=self.cat_b,  # wrong tenant!
            price=3,
        )
        out, err = StringIO(), StringIO()
        with self.assertRaises(SystemExit) as ctx:
            call_command("tenant_health_check", stdout=out, stderr=err)
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("PROBLEM", err.getvalue())
