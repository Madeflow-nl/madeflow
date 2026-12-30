"""Modeltests voor product/categorie-velden die niet bij een service horen."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from products.models import Product, ProductCategory


class HideFromWebshopFieldTests(MadeFlowTestCase):
    """De additieve alleen-kassa-vlaggen (COMMIT_1, datamodel)."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(name="Balie-brood", tenant=self.tenant)
        self.category = ProductCategory.objects.create(tenant=self.tenant, name="Balie-only")

    def test_product_hide_from_webshop_default_false(self) -> None:
        """Bestaande producten blijven zichtbaar: default is False, niet verborgen."""
        self.product.refresh_from_db()
        self.assertFalse(self.product.hide_from_webshop)

    def test_category_hide_products_from_webshop_default_false(self) -> None:
        """Bestaande categorieen blijven zichtbaar: default is False."""
        self.category.refresh_from_db()
        self.assertFalse(self.category.hide_products_from_webshop)

    def test_product_hide_from_webshop_settable(self) -> None:
        """De product-vlag is zetbaar en blijft bewaard na opslaan."""
        self.product.hide_from_webshop = True
        self.product.save(update_fields=["hide_from_webshop"])
        self.product.refresh_from_db()
        self.assertTrue(self.product.hide_from_webshop)

    def test_category_hide_products_from_webshop_settable(self) -> None:
        """De categorie-vlag is zetbaar en blijft bewaard na opslaan."""
        self.category.hide_products_from_webshop = True
        self.category.save(update_fields=["hide_products_from_webshop"])
        self.category.refresh_from_db()
        self.assertTrue(self.category.hide_products_from_webshop)
