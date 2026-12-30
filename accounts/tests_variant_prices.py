"""COMMIT_6: featured/reminder toont de variant-prijs (erven + eigen).

Dekt de fix in accounts.services._get_featured_products (reminder-emails) waar
voorheen get_default_price werd gebruikt zonder parent-fallback, zodat een
direct-uitgelichte ervende variant geen prijs toonde.
"""

from __future__ import annotations

from decimal import Decimal

from accounts.services import _get_featured_products
from core.test_base import MadeFlowTestCase
from products.models import Product, ProductPrice


class FeaturedProductsVariantPriceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.parent = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.parent, category=self.price_category, price=Decimal("10.00")
        )

    def _featured(self, name: str) -> dict[str, str] | None:
        items = _get_featured_products(self.tenant)
        matches = [i for i in items if i["name"] == name]
        return matches[0] if matches else None

    def test_featured_inheriting_variant_shows_parent_price(self) -> None:
        """Uitgelichte variant zonder eigen prijs erft de hoofdproduct-prijs."""
        Product.objects.create(
            tenant=self.tenant,
            name="Brood groot",
            vat_category=self.vat_laag,
            is_active=True,
            is_featured=True,
            parent=self.parent,
        )
        item = self._featured("Brood groot")
        self.assertIsNotNone(item)
        assert item is not None
        # 10.00 excl * 1.09 = 10.90 incl
        self.assertEqual(item["price"], "10,90")  # NL-notatie (76T018)

    def test_featured_variant_own_price_wins(self) -> None:
        """Uitgelichte variant met eigen prijs toont die, niet de parent-prijs."""
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Brood XL",
            vat_category=self.vat_laag,
            is_active=True,
            is_featured=True,
            parent=self.parent,
        )
        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("13.00")
        )
        item = self._featured("Brood XL")
        self.assertIsNotNone(item)
        assert item is not None
        # 13.00 excl * 1.09 = 14.17 incl
        self.assertEqual(item["price"], "14,17")
