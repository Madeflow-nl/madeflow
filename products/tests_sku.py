"""Tests for SKU generation and uniqueness."""

from django.db import IntegrityError
from django.test import TestCase

from core.models import Tenant
from products.models import Product


class TestSkuGeneration(TestCase):
    """Tests for Product SKU auto-generation and unique constraint."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_auto_sku_on_create(self) -> None:
        """Product zonder SKU krijgt automatisch een unieke SKU."""
        product = Product.objects.create(name="Test", tenant=self.tenant)
        self.assertTrue(product.sku.startswith("SKU-"))

    def test_sku_unique_per_tenant(self) -> None:
        """Twee producten van dezelfde tenant kunnen niet dezelfde SKU hebben."""
        Product.objects.create(name="A", sku="SKU-0001", tenant=self.tenant)
        with self.assertRaises(IntegrityError):
            Product.objects.create(name="B", sku="SKU-0001", tenant=self.tenant)

    def test_sku_same_across_tenants(self) -> None:
        """Twee producten van verschillende tenants mogen dezelfde SKU hebben."""
        tenant2 = Tenant.objects.create(name="Tenant 2", slug="tenant-2")
        Product.objects.create(name="A", sku="SKU-0001", tenant=self.tenant)
        p2 = Product.objects.create(name="B", sku="SKU-0001", tenant=tenant2)
        self.assertEqual(p2.sku, "SKU-0001")

    def test_sku_sequential(self) -> None:
        """Gegenereerde SKU's zijn sequentieel."""
        p1 = Product.objects.create(name="A", tenant=self.tenant)
        p2 = Product.objects.create(name="B", tenant=self.tenant)
        num1 = int(p1.sku.split("-")[1])
        num2 = int(p2.sku.split("-")[1])
        self.assertEqual(num2, num1 + 1)

    def test_custom_sku_preserved(self) -> None:
        """Handmatig ingevulde SKU wordt niet overschreven."""
        product = Product.objects.create(name="Test", sku="CUSTOM-123", tenant=self.tenant)
        self.assertEqual(product.sku, "CUSTOM-123")
