"""Tests for copy_stock_production service and endpoint."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase

from core.models import Tenant, TenantStaff
from core.test_base import FrozenTimeMixin
from production.dataclasses import CopyResult
from production.models import StockProduction
from production.services import copy_stock_production
from products.models import PriceCategory, Product, ProductPrice, VatCategory


class CopyStockTestCase(TestCase):
    """Base test case for copy stock tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="btw-laag",
            defaults={"name": "BTW Laag", "rate": Decimal("0.0900")},
        )[0]
        self.price_cat = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )[0]

        self.source_date = date(2026, 3, 16)
        self.target_date = date(2026, 3, 17)

    def _create_product(self, name: str, sku: str, is_archived: bool = False) -> Product:
        """Create a product with price."""
        product = Product.objects.create(
            tenant=self.tenant,
            name=name,
            sku=sku,
            is_active=True,
            vat_category=self.vat,
            is_archived=is_archived,
        )
        ProductPrice.objects.create(product=product, category=self.price_cat, price=Decimal("5.00"))
        return product

    def _create_stock(
        self, product: Product, production_date: date, quantity: int, note: str = ""
    ) -> StockProduction:
        """Create a StockProduction entry."""
        return StockProduction.objects.create(
            tenant=self.tenant,
            product=product,
            production_date=production_date,
            quantity=quantity,
            note=note,
        )


class TestCopyStockService(CopyStockTestCase):
    """Tests for copy_stock_production service function."""

    def test_happy_path_copies_five_products(self) -> None:
        """Copy 5 products from source to target date."""
        products = [self._create_product(f"Product {i}", f"P{i:03d}") for i in range(5)]
        for i, product in enumerate(products):
            self._create_stock(product, self.source_date, (i + 1) * 10)

        result = copy_stock_production(
            self.tenant, self.source_date, self.target_date, dry_run=False
        )

        self.assertEqual(result.copied, 5)
        self.assertEqual(result.overwritten, 0)
        self.assertEqual(result.skipped_archived, 0)

        # Verify data was actually copied
        target_entries = StockProduction.objects.filter(
            tenant=self.tenant, production_date=self.target_date
        )
        self.assertEqual(target_entries.count(), 5)

    def test_archived_product_skipped(self) -> None:
        """Archived products on source date are skipped."""
        active = self._create_product("Desembrood", "DSM001")
        archived = self._create_product("Oud Brood", "OUD001", is_archived=True)
        self._create_stock(active, self.source_date, 10)
        self._create_stock(archived, self.source_date, 5)

        result = copy_stock_production(
            self.tenant, self.source_date, self.target_date, dry_run=False
        )

        self.assertEqual(result.copied, 1)
        self.assertEqual(result.skipped_archived, 1)

        # Only active product copied
        target_entries = StockProduction.objects.filter(
            tenant=self.tenant, production_date=self.target_date
        )
        self.assertEqual(target_entries.count(), 1)
        entry = target_entries.first()
        assert entry is not None
        self.assertEqual(entry.product, active)

    def test_existing_stock_overwritten_not_summed(self) -> None:
        """Existing stock on target date is overwritten, not added."""
        product = self._create_product("Desembrood", "DSM001")
        self._create_stock(product, self.source_date, 20, note="van bron")
        self._create_stock(product, self.target_date, 5, note="oud")

        result = copy_stock_production(
            self.tenant, self.source_date, self.target_date, dry_run=False
        )

        self.assertEqual(result.copied, 0)
        self.assertEqual(result.overwritten, 1)

        # Verify overwritten, not summed
        target = StockProduction.objects.get(
            tenant=self.tenant, product=product, production_date=self.target_date
        )
        self.assertEqual(target.quantity, 20)
        self.assertEqual(target.note, "van bron")

    def test_empty_source_returns_zeros(self) -> None:
        """Empty source date returns CopyResult with all zeros."""
        result = copy_stock_production(
            self.tenant, self.source_date, self.target_date, dry_run=False
        )

        self.assertEqual(result, CopyResult(0, 0, 0))

    def test_dry_run_does_not_modify_data(self) -> None:
        """dry_run=True calculates result without modifying data."""
        product = self._create_product("Desembrood", "DSM001")
        self._create_stock(product, self.source_date, 10)

        result = copy_stock_production(
            self.tenant, self.source_date, self.target_date, dry_run=True
        )

        self.assertEqual(result.copied, 1)
        self.assertEqual(result.overwritten, 0)

        # No data created on target
        self.assertFalse(
            StockProduction.objects.filter(
                tenant=self.tenant, production_date=self.target_date
            ).exists()
        )

    def test_dry_run_false_modifies_data(self) -> None:
        """dry_run=False actually creates the stock entries."""
        product = self._create_product("Desembrood", "DSM001")
        self._create_stock(product, self.source_date, 10)

        result = copy_stock_production(
            self.tenant, self.source_date, self.target_date, dry_run=False
        )

        self.assertEqual(result.copied, 1)
        self.assertTrue(
            StockProduction.objects.filter(
                tenant=self.tenant, product=product, production_date=self.target_date
            ).exists()
        )

    def test_dry_run_detects_overwrite(self) -> None:
        """dry_run=True correctly reports overwrites."""
        product = self._create_product("Desembrood", "DSM001")
        self._create_stock(product, self.source_date, 10)
        self._create_stock(product, self.target_date, 5)

        result = copy_stock_production(
            self.tenant, self.source_date, self.target_date, dry_run=True
        )

        self.assertEqual(result.copied, 0)
        self.assertEqual(result.overwritten, 1)

        # Target entry unchanged
        target = StockProduction.objects.get(
            tenant=self.tenant, product=product, production_date=self.target_date
        )
        self.assertEqual(target.quantity, 5)

    def test_atomic_rollback_on_error(self) -> None:
        """On error during copy, no data is modified (atomic transaction)."""
        products = [self._create_product(f"Product {i}", f"P{i:03d}") for i in range(3)]
        for product in products:
            self._create_stock(product, self.source_date, 10)

        with patch.object(
            StockProduction.objects,
            "update_or_create",
            side_effect=[
                (StockProduction(), True),  # First succeeds
                RuntimeError("DB error"),  # Second fails
            ],
        ):
            with self.assertRaises(RuntimeError):
                copy_stock_production(
                    self.tenant, self.source_date, self.target_date, dry_run=False
                )

        # No entries created on target (rolled back)
        self.assertEqual(
            StockProduction.objects.filter(
                tenant=self.tenant, production_date=self.target_date
            ).count(),
            0,
        )


class TestCopyStockView(FrozenTimeMixin, CopyStockTestCase):
    """Tests for copy_stock_production_view endpoint.

    Vandaag = de brondag (16 maart): kopiëren mag van vandaag of eerder naar
    vandaag of later.
    """

    FIXED_NOW = datetime(2026, 3, 16, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        self.client = Client()
        self.user = User.objects.create_user(username="baker", password="testpass123")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.url = "/production/copy-stock/"

    def test_invalid_json_returns_400(self) -> None:
        """Invalid JSON body returns 400."""
        resp = self.client.post(self.url, data="not json", content_type="application/json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("error", resp.json())

    def test_missing_fields_returns_400(self) -> None:
        """Missing required fields return 400."""
        resp = self.client.post(
            self.url,
            data=json.dumps({"source_date": "2026-03-16"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_invalid_date_returns_400(self) -> None:
        """Invalid date format returns 400."""
        resp = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "source_date": "not-a-date",
                    "target_date": "2026-03-17",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_copy_creates_stock_and_returns_success_message(self) -> None:
        """Direct copy creates records and returns Europese datum in message."""
        product = self._create_product("Desembrood", "DSM001")
        self._create_stock(product, self.source_date, 10)

        resp = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "source_date": "2026-03-16",
                    "target_date": "2026-03-17",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertIn("16-03-2026", data["message"])

        # Verify record was actually created
        self.assertTrue(
            StockProduction.objects.filter(
                tenant=self.tenant,
                product=product,
                production_date=self.target_date,
            ).exists()
        )

    def test_empty_source_returns_not_found_message(self) -> None:
        """Empty source date returns success=false with correct message."""
        resp = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "source_date": "2026-03-16",
                    "target_date": "2026-03-17",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["success"])
        self.assertIn("16-03-2026", data["message"])

    def test_requires_login(self) -> None:
        """Anonymous users get redirected."""
        self.client.logout()
        resp = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "source_date": "2026-03-16",
                    "target_date": "2026-03-17",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 302)

    def test_get_not_allowed(self) -> None:
        """GET request returns 405."""
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 405)
