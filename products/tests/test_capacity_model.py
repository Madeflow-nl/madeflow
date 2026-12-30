"""Tests for daily_capacity fields and DailyCapacityOverride model."""

from __future__ import annotations

from datetime import date

from django.db import IntegrityError

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import DailyCapacityOverride, PeriodCapacityLimit, Product


class ProductCapacityFieldTests(MadeFlowTestCase):
    """Tests for Product.daily_capacity and low_stock_threshold."""

    def test_daily_capacity_default_none(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        product.refresh_from_db()
        self.assertIsNone(product.daily_capacity)

    def test_daily_capacity_set_and_retrieve(self) -> None:
        product = Product.objects.create(name="Croissant", tenant=self.tenant, daily_capacity=20)
        product.refresh_from_db()
        self.assertEqual(product.daily_capacity, 20)

    def test_low_stock_threshold_default_3(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        product.refresh_from_db()
        self.assertEqual(product.low_stock_threshold, 3)

    def test_weekly_capacity_default_none(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        product.refresh_from_db()
        self.assertIsNone(product.weekly_capacity)

    def test_weekly_capacity_set_and_retrieve(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=40)
        product.refresh_from_db()
        self.assertEqual(product.weekly_capacity, 40)

    def test_hide_flags_default_false(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        product.refresh_from_db()
        self.assertFalse(product.hide_outside_availability)
        self.assertFalse(product.hide_when_sold_out)


class CapacityRootTests(MadeFlowTestCase):
    """Tests for Product.capacity_root property."""

    def test_standalone_returns_self(self) -> None:
        product = Product.objects.create(name="Desembrood", tenant=self.tenant, daily_capacity=10)
        self.assertEqual(product.capacity_root, product)

    def test_variant_returns_parent(self) -> None:
        parent = Product.objects.create(name="Desembrood", tenant=self.tenant, daily_capacity=10)
        variant = Product.objects.create(
            name="Desembrood groot",
            tenant=self.tenant,
            parent=parent,
            variant_name="Groot",
        )
        self.assertEqual(variant.capacity_root, parent)


class DailyCapacityOverrideTests(MadeFlowTestCase):
    """Tests for DailyCapacityOverride model."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="Croissant", tenant=self.tenant, daily_capacity=20
        )

    def test_unique_together_product_date(self) -> None:
        day = date(2026, 4, 1)
        DailyCapacityOverride.objects.create(
            product=self.product, date=day, capacity=10, tenant=self.tenant
        )
        with self.assertRaises(IntegrityError):
            DailyCapacityOverride.objects.create(
                product=self.product, date=day, capacity=5, tenant=self.tenant
            )

    def test_str(self) -> None:
        override = DailyCapacityOverride.objects.create(
            product=self.product,
            date=date(2026, 4, 1),
            capacity=10,
            tenant=self.tenant,
        )
        self.assertIn("Croissant", str(override))
        self.assertIn("2026-04-01", str(override))


class DailyCapacityOverrideTenantTests(TwoTenantTestCase):
    """Tests for DailyCapacityOverride.objects.for_tenant()."""

    def test_for_tenant_filters_correctly(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=20)
        other_product = Product.objects.create(
            name="Brood", tenant=self.other_tenant, daily_capacity=15
        )
        day = date(2026, 4, 1)
        DailyCapacityOverride.objects.create(
            product=product, date=day, capacity=10, tenant=self.tenant
        )
        DailyCapacityOverride.objects.create(
            product=other_product, date=day, capacity=5, tenant=self.other_tenant
        )

        qs = DailyCapacityOverride.objects.for_tenant(self.tenant)
        self.assertEqual(qs.count(), 1)
        self.assertEqual(qs.first().tenant, self.tenant)


class PeriodCapacityLimitTests(MadeFlowTestCase):
    """Tests for PeriodCapacityLimit model."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(name="Stol", tenant=self.tenant, daily_capacity=20)

    def test_create_and_retrieve(self) -> None:
        limit = PeriodCapacityLimit.objects.create(
            product=self.product,
            start_date=date(2026, 12, 20),
            end_date=date(2026, 12, 26),
            capacity=100,
            tenant=self.tenant,
        )
        limit.refresh_from_db()
        self.assertEqual(limit.capacity, 100)
        self.assertEqual(limit.product, self.product)
        self.assertEqual(limit.tenant, self.tenant)

    def test_str(self) -> None:
        limit = PeriodCapacityLimit.objects.create(
            product=self.product,
            start_date=date(2026, 12, 20),
            end_date=date(2026, 12, 26),
            capacity=100,
            tenant=self.tenant,
        )
        self.assertIn("Stol", str(limit))
        self.assertIn("2026-12-20", str(limit))
        self.assertIn("2026-12-26", str(limit))


class PeriodCapacityLimitTenantTests(TwoTenantTestCase):
    """Tests for PeriodCapacityLimit.objects.for_tenant() (cross-tenant isolatie)."""

    def test_for_tenant_filters_correctly(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        other_product = Product.objects.create(name="Stol", tenant=self.other_tenant)
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=date(2026, 12, 20),
            end_date=date(2026, 12, 26),
            capacity=100,
            tenant=self.tenant,
        )
        PeriodCapacityLimit.objects.create(
            product=other_product,
            start_date=date(2026, 12, 20),
            end_date=date(2026, 12, 26),
            capacity=50,
            tenant=self.other_tenant,
        )

        qs = PeriodCapacityLimit.objects.for_tenant(self.tenant)
        self.assertEqual(qs.count(), 1)
        self.assertEqual(qs.first().tenant, self.tenant)
