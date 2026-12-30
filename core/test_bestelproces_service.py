"""Unit tests for core.services.bestelproces.update_shipping_fee.

These tests verify the service in isolation. View-level integration is
covered in branding/tests_integration.py::SettingsShippingFeeTest.
"""

from __future__ import annotations

from decimal import Decimal

from core.services.bestelproces import update_shipping_fee
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import Product, ProductPrice, VatCategory


class UpdateShippingFeeTest(MadeFlowTestCase):
    """Service-level tests for update_shipping_fee on a single tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.vat_hoog, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "Hoog", "rate": Decimal("0.21")},
        )
        self.shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIP-UNIT",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_hoog,
        )
        self.shipping_price = ProductPrice.objects.create(
            product=self.shipping_product,
            category=self.price_category,
            price=Decimal("6.95"),
        )

    def test_update_shipping_fee_updates_retail_price(self) -> None:
        """Het getypte bedrag is incl btw: 8,50 op 21% wordt 7,024793 excl (ADR-0006)."""
        update_shipping_fee(self.tenant, Decimal("8.50"))

        self.shipping_price.refresh_from_db()
        self.assertEqual(self.shipping_price.price, Decimal("7.024793"))

    def test_update_shipping_fee_zero_is_allowed(self) -> None:
        """Setting the shipping fee to 0.00 is valid."""
        update_shipping_fee(self.tenant, Decimal("0.00"))

        self.shipping_price.refresh_from_db()
        self.assertEqual(self.shipping_price.price, Decimal("0.00"))

    def test_update_shipping_fee_no_shipping_product_is_noop(self) -> None:
        """Fail-closed: no active shipping product = no change, no crash."""
        self.shipping_product.is_active = False
        self.shipping_product.save(update_fields=["is_active"])

        # Should not raise
        update_shipping_fee(self.tenant, Decimal("99.99"))

        # Price unchanged
        self.shipping_price.refresh_from_db()
        self.assertEqual(self.shipping_price.price, Decimal("6.95"))


class UpdateShippingFeeTenantIsolationTest(TwoTenantTestCase):
    """Verify update_shipping_fee on tenant A never touches tenant B."""

    def setUp(self) -> None:
        super().setUp()

        # Tenant A shipping product + retail price
        self.vat_a, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "Hoog", "rate": Decimal("0.21")},
        )
        self.shipping_a = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten A",
            sku="SHIP-A",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_a,
        )
        self.price_a = ProductPrice.objects.create(
            product=self.shipping_a,
            category=self.price_category,
            price=Decimal("5.00"),
        )

        # Tenant B shipping product + retail price
        self.vat_b, _ = VatCategory.objects.get_or_create(
            tenant=self.other_tenant,
            slug="hoog",
            defaults={"name": "Hoog", "rate": Decimal("0.21")},
        )
        self.shipping_b = Product.objects.create(
            tenant=self.other_tenant,
            name="Verzendkosten B",
            sku="SHIP-B",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_b,
        )
        self.price_b = ProductPrice.objects.create(
            product=self.shipping_b,
            category=self.other_price_category,
            price=Decimal("7.00"),
        )

    def test_update_shipping_fee_tenant_isolation(self) -> None:
        """Updating tenant A's shipping fee must not touch tenant B's."""
        update_shipping_fee(self.tenant, Decimal("9.99"))

        self.price_a.refresh_from_db()
        self.price_b.refresh_from_db()

        # 9,99 incl 21% wordt 8,256198 excl.
        self.assertEqual(self.price_a.price, Decimal("8.256198"))
        self.assertEqual(self.price_b.price, Decimal("7.00"))
