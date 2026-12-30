"""Tests for auto-materialization triggers.

Verifies that derived ProductPrice records are automatically created/updated
when source prices change or when PriceCategories are created/updated.
"""

from __future__ import annotations

from decimal import Decimal

from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase
from products.models import PriceCategory, Product, ProductPrice

BASE_URL = "/api/products/manage/"


class SourcePriceChangeTriggerTests(MadeFlowTestCase):
    """Tests for trigger 3A: source price change → derived price update."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)

        self.derived = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Zakelijk",
            slug="zakelijk",
            source_category=self.price_category,
            discount_percentage=Decimal("10.00"),
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.source_pp = ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("10.00"),
        )

    def test_update_source_price_creates_derived_record(self) -> None:
        """Updating retail price triggers materialization of derived record."""
        self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"prices": [{"id": self.source_pp.pk, "price": "12.00"}]},
            format="json",
        )
        derived_pp = ProductPrice.objects.filter(
            product=self.product, category=self.derived
        ).first()
        self.assertIsNotNone(derived_pp)
        assert derived_pp is not None
        # 12.00 * 0.90 = 10.80
        self.assertEqual(derived_pp.price, Decimal("10.80"))
        self.assertFalse(derived_pp.is_manually_set)

    def test_update_source_price_updates_existing_derived(self) -> None:
        """Existing non-manual derived record gets updated when source changes."""
        ProductPrice.objects.create(
            product=self.product,
            category=self.derived,
            price=Decimal("9.00"),
            is_manually_set=False,
        )
        self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"prices": [{"id": self.source_pp.pk, "price": "20.00"}]},
            format="json",
        )
        derived_pp = ProductPrice.objects.get(product=self.product, category=self.derived)
        # 20.00 * 0.90 = 18.00
        self.assertEqual(derived_pp.price, Decimal("18.00"))

    def test_manual_derived_not_overwritten(self) -> None:
        """Manual override on derived price is not overwritten by source change."""
        ProductPrice.objects.create(
            product=self.product,
            category=self.derived,
            price=Decimal("7.50"),
            is_manually_set=True,
        )
        self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"prices": [{"id": self.source_pp.pk, "price": "20.00"}]},
            format="json",
        )
        derived_pp = ProductPrice.objects.get(product=self.product, category=self.derived)
        self.assertEqual(derived_pp.price, Decimal("7.50"))
        self.assertTrue(derived_pp.is_manually_set)


class NewProductPriceTriggerTests(MadeFlowTestCase):
    """Tests for trigger 3B: new product with price → derived records created."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)

        self.derived = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Zakelijk",
            slug="zakelijk",
            source_category=self.price_category,
            discount_percentage=Decimal("10.00"),
        )

    def test_new_price_on_product_triggers_derived(self) -> None:
        """Creating a new price for a product triggers derived materialization."""
        product = Product.objects.create(
            tenant=self.tenant,
            name="Nieuw Brood",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.api.patch(
            f"{BASE_URL}{product.pk}/",
            {"category": self.price_category.pk, "price": "15.00"},
            format="json",
        )
        derived_pp = ProductPrice.objects.filter(product=product, category=self.derived).first()
        self.assertIsNotNone(derived_pp)
        assert derived_pp is not None
        # 15.00 * 0.90 = 13.50
        self.assertEqual(derived_pp.price, Decimal("13.50"))


class ManuallySetFlagTests(MadeFlowTestCase):
    """Tests for commit 4: is_manually_set flag on manual edits."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)

        self.derived = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Zakelijk",
            slug="zakelijk",
            source_category=self.price_category,
            discount_percentage=Decimal("10.00"),
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("10.00"),
        )

    def test_update_derived_price_sets_manually_set(self) -> None:
        """Updating an existing derived price sets is_manually_set=True."""
        from pricing.materialization import materialize_derived_prices

        materialize_derived_prices(self.derived)
        derived_pp = ProductPrice.objects.get(product=self.product, category=self.derived)
        self.assertFalse(derived_pp.is_manually_set)

        self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"prices": [{"id": derived_pp.pk, "price": "7.00"}]},
            format="json",
        )
        derived_pp.refresh_from_db()
        self.assertEqual(derived_pp.price, Decimal("7.00"))
        self.assertTrue(derived_pp.is_manually_set)

    def test_create_new_derived_price_sets_manually_set(self) -> None:
        """Creating a new price for a derived category sets is_manually_set=True."""
        self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"category": self.derived.pk, "price": "7.00"},
            format="json",
        )
        derived_pp = ProductPrice.objects.get(product=self.product, category=self.derived)
        self.assertTrue(derived_pp.is_manually_set)

    def test_update_non_derived_price_does_not_set_manually_set(self) -> None:
        """Updating a non-derived category price does NOT set is_manually_set."""
        retail_pp = ProductPrice.objects.get(product=self.product, category=self.price_category)
        self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"prices": [{"id": retail_pp.pk, "price": "12.00"}]},
            format="json",
        )
        retail_pp.refresh_from_db()
        self.assertFalse(retail_pp.is_manually_set)

    def test_manual_derived_survives_source_update(self) -> None:
        """After manual edit, source price change does not overwrite."""
        from pricing.materialization import materialize_derived_prices

        materialize_derived_prices(self.derived)
        derived_pp = ProductPrice.objects.get(product=self.product, category=self.derived)

        # Manually edit derived price
        self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"prices": [{"id": derived_pp.pk, "price": "7.00"}]},
            format="json",
        )

        # Now update source price
        retail_pp = ProductPrice.objects.get(product=self.product, category=self.price_category)
        self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"prices": [{"id": retail_pp.pk, "price": "20.00"}]},
            format="json",
        )

        derived_pp.refresh_from_db()
        self.assertEqual(derived_pp.price, Decimal("7.00"))
        self.assertTrue(derived_pp.is_manually_set)
