"""Tests for daily_capacity in product form, serializer and changelog."""

from __future__ import annotations

from datetime import date

from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase
from products.models import PeriodCapacityLimit, Product, ProductChangeLog
from products.services.availability import get_bulk_availability

BASE_URL = "/api/products/manage/"


class CapacitySerializerTests(MadeFlowTestCase):
    """Tests for daily_capacity via ProductManagementSerializer PATCH."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        self.product = Product.objects.create(name="Brood", tenant=self.tenant)

    def test_patch_daily_capacity(self) -> None:
        resp = self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"daily_capacity": 20},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.product.refresh_from_db()
        self.assertEqual(self.product.daily_capacity, 20)

    def test_patch_daily_capacity_null(self) -> None:
        self.product.daily_capacity = 20
        self.product.save(update_fields=["daily_capacity"])
        resp = self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"daily_capacity": None},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.product.refresh_from_db()
        self.assertIsNone(self.product.daily_capacity)

    def test_validation_threshold_greater_than_capacity(self) -> None:
        resp = self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"daily_capacity": 5, "low_stock_threshold": 10},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_changelog_records_daily_capacity_change(self) -> None:
        self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {"daily_capacity": 15},
            format="json",
        )
        # Expliciete id-volgorde i.p.v. kale .last(): deterministisch bij gelijke created_at.
        logs = ProductChangeLog.objects.filter(product=self.product, action="updated")
        log = logs.order_by("id").last()
        self.assertIsNotNone(log)
        self.assertIn("daily_capacity", log.changes)  # type: ignore[union-attr]

    def test_period_capacity_zero_accepted_and_saved(self) -> None:
        """Nul is een aantal: 'deze periode niks verkopen' mag door de serializer."""
        resp = self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {
                "period_limits": [
                    {"start_date": "2026-04-13", "end_date": "2026-04-19", "capacity": 0}
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        limit = PeriodCapacityLimit.objects.get(product=self.product, tenant=self.tenant)
        self.assertEqual(limit.capacity, 0)

    def test_period_capacity_zero_means_sold_out(self) -> None:
        """End-to-end semantiek: capacity 0 in de periode = uitverkocht op die datum."""
        self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {
                "period_limits": [
                    {"start_date": "2026-04-13", "end_date": "2026-04-19", "capacity": 0}
                ]
            },
            format="json",
        )
        result = get_bulk_availability([self.product.pk], date(2026, 4, 15), self.tenant)
        info = result[self.product.pk]
        assert info is not None
        self.assertEqual(info.available, 0)
        self.assertTrue(info.is_sold_out)

    def test_period_capacity_negative_rejected(self) -> None:
        """Negatief blijft een nette 400 (serializer-validatie)."""
        resp = self.api.patch(
            f"{BASE_URL}{self.product.pk}/",
            {
                "period_limits": [
                    {"start_date": "2026-04-13", "end_date": "2026-04-19", "capacity": -1}
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(PeriodCapacityLimit.objects.filter(product=self.product).exists())

    def test_patch_variant_ignores_parent_capacity(self) -> None:
        """Variant product should still save; capacity lives on parent."""
        parent = Product.objects.create(name="Parent", tenant=self.tenant, daily_capacity=20)
        variant = Product.objects.create(name="Variant", tenant=self.tenant, parent=parent)
        resp = self.api.patch(
            f"{BASE_URL}{variant.pk}/",
            {"daily_capacity": 10},
            format="json",
        )
        # Variant can technically store the field, but capacity_root is parent
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(variant.capacity_root.pk, parent.pk)
