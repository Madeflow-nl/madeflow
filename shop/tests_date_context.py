"""Tests that date context flows correctly through product views."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from django.test import override_settings
from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation
from products.models import Product, ProductPrice

SHOP_DOMAIN = "testbakkerij.nl"


@override_settings(ALLOWED_HOSTS=["*"])
class ProductsAPIDateFilterTests(MadeFlowTestCase):
    """GET /api/products/?date= — availability reflected in is_available field."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            is_active=True,
            open_days=[1, 2, 3, 4, 5, 6, 7],
        )

        # Wednesday-only product
        self.wed_product = Product.objects.create(
            tenant=self.tenant,
            name="Woensdagbrood",
            sku="WED-001",
            is_active=True,
            vat_category=self.vat_laag,
            available_days=[3],  # woensdag
        )
        ProductPrice.objects.create(
            product=self.wed_product,
            category=self.price_category,
            price=Decimal("4.50"),
            is_available=True,
        )

        # Always-available product
        self.daily_product = Product.objects.create(
            tenant=self.tenant,
            name="Dagelijks Brood",
            sku="DAILY-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.daily_product,
            category=self.price_category,
            price=Decimal("3.00"),
            is_available=True,
        )

        self.api = APIClient()

    def _get_products(self, **params: str) -> list[dict[str, Any]]:
        resp = self.api.get("/api/products/", params, HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        return resp.data  # type: ignore[no-any-return]

    def test_no_date_all_available(self) -> None:
        products = self._get_products()
        for p in products:
            self.assertTrue(p["is_available"], f"{p['name']} should be available without date")

    def test_wednesday_date_both_available(self) -> None:
        # Find a Wednesday
        today = datetime.date.today()
        wed = today + datetime.timedelta(days=(2 - today.weekday()) % 7 + 7)
        products = self._get_products(date=wed.isoformat())
        names = {p["name"] for p in products if p["is_available"]}
        self.assertIn("Woensdagbrood", names)
        self.assertIn("Dagelijks Brood", names)

    def test_saturday_date_wednesday_product_unavailable(self) -> None:
        # Find a Saturday
        today = datetime.date.today()
        sat = today + datetime.timedelta(days=(5 - today.weekday()) % 7 + 7)
        products = self._get_products(date=sat.isoformat())
        avail_map = {p["name"]: p["is_available"] for p in products}
        self.assertFalse(avail_map.get("Woensdagbrood", True))
        self.assertTrue(avail_map.get("Dagelijks Brood", False))

    def test_invalid_date_all_available(self) -> None:
        products = self._get_products(date="not-a-date")
        for p in products:
            self.assertTrue(p["is_available"])

    def test_seasonal_product_outside_range(self) -> None:
        seasonal = Product.objects.create(
            tenant=self.tenant,
            name="Kerstbrood",
            sku="XMAS-001",
            is_active=True,
            vat_category=self.vat_laag,
            available_from=datetime.date(2026, 12, 1),
            available_until=datetime.date(2026, 12, 31),
        )
        ProductPrice.objects.create(
            product=seasonal,
            category=self.price_category,
            price=Decimal("12.00"),
            is_available=True,
        )
        # Query for a date outside December
        products = self._get_products(date="2026-06-15")
        avail_map = {p["name"]: p["is_available"] for p in products}
        self.assertFalse(avail_map.get("Kerstbrood", True))
