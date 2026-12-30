"""Tests for ensure_shipping_product utility."""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from products.models import PriceCategory, Product, ProductPrice, VatCategory
from products.utils import ensure_shipping_product


class EnsureShippingProductTests(TestCase):
    """Tests for ensure_shipping_product(self.tenant)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.get(pk=1)

    def test_creates_shipping_product_when_none_exists(self) -> None:
        """Shipping product is created with correct defaults."""
        product = ensure_shipping_product(self.tenant)

        self.assertEqual(product.name, "Verzendkosten")
        self.assertEqual(product.sku, "SHIP-001")
        self.assertTrue(product.is_shipping_fee)
        self.assertTrue(product.is_active)
        self.assertIsNotNone(product.vat_category)
        assert product.vat_category is not None
        self.assertEqual(product.vat_category.slug, "hoog")
        self.assertEqual(product.vat_category.rate, Decimal("0.2100"))

    def test_creates_retail_price_at_zero(self) -> None:
        """Retail ProductPrice is created at EUR 0.00."""
        product = ensure_shipping_product(self.tenant)

        retail_price = ProductPrice.objects.get(product=product, category__slug="retail")
        self.assertEqual(retail_price.price, Decimal("0.00"))

    def test_idempotent_no_duplicates(self) -> None:
        """Calling twice does not create duplicate products or prices."""
        first = ensure_shipping_product(self.tenant)
        second = ensure_shipping_product(self.tenant)

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Product.objects.filter(is_shipping_fee=True).count(), 1)
        self.assertEqual(
            ProductPrice.objects.filter(product=first, category__slug="retail").count(),
            1,
        )

    def test_does_not_overwrite_existing_price(self) -> None:
        """Existing retail price is not reset to 0 on second call."""
        product = ensure_shipping_product(self.tenant)

        ProductPrice.objects.filter(product=product, category__slug="retail").update(
            price=Decimal("6.95")
        )

        ensure_shipping_product(self.tenant)

        retail_price = ProductPrice.objects.get(product=product, category__slug="retail")
        self.assertEqual(retail_price.price, Decimal("6.95"))

    def test_creates_vat_category_if_missing(self) -> None:
        """VatCategory 'hoog' is created if it does not exist."""
        VatCategory.objects.filter(slug="hoog").delete()

        product = ensure_shipping_product(self.tenant)

        vat = VatCategory.objects.get(slug="hoog")
        self.assertEqual(vat.rate, Decimal("0.2100"))
        assert product.vat_category is not None
        self.assertEqual(product.vat_category.pk, vat.pk)

    def test_creates_price_category_if_missing(self) -> None:
        """PriceCategory 'retail' is created if it does not exist."""
        PriceCategory.objects.filter(slug="retail").delete()

        product = ensure_shipping_product(self.tenant)

        retail = PriceCategory.objects.get(slug="retail")
        self.assertTrue(retail.display_incl_vat)
        price = ProductPrice.objects.get(product=product, category=retail)
        self.assertEqual(price.price, Decimal("0.00"))
