"""Tests for capacity override in production dag-API."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderLine
from products.models import DailyCapacityOverride, Product, ProductCategory

DAY = date(2026, 4, 15)
DAY_STR = "2026-04-15"
PICKUP_DAY = date(2026, 4, 16)  # DAY + 1 bij production_lead_days=1
DAG_URL = f"/production/api/dag/{DAY_STR}/"


class _DagApiMixin:
    """Helper for dag-API calls."""

    def _get_dag(self, day_str: str = DAY_STR) -> dict[str, Any]:
        url = f"/production/api/dag/{day_str}/"
        resp = self.client.get(url)  # type: ignore[attr-defined]
        self.assertEqual(resp.status_code, 200)  # type: ignore[attr-defined]
        result: dict[str, Any] = json.loads(resp.content)
        return result

    def _post_dag(self, day_str: str = DAY_STR, **payload: object) -> dict[str, Any]:
        url = f"/production/api/dag/{day_str}/"
        resp = self.client.post(  # type: ignore[attr-defined]
            url,
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)  # type: ignore[attr-defined]
        result: dict[str, Any] = json.loads(resp.content)
        return result

    def _find_product_in_response(
        self, data: dict[str, Any], product_id: int
    ) -> dict[str, Any] | None:
        for cat in data["categories"]:
            for p in cat["products"]:
                if p["product_id"] == product_id:
                    found: dict[str, Any] = p
                    return found
        return None


class DagApiCapacityGetTests(_DagApiMixin, MadeFlowTestCase):
    """Tests for GET dag-API capacity fields."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.production_lead_days = 0
        self.tenant.save(update_fields=["production_lead_days"])
        self.category = ProductCategory.objects.create(
            name="Brood", tenant=self.tenant, slug="brood", display_order=1
        )
        self.product = Product.objects.create(
            name="Desembrood",
            tenant=self.tenant,
            daily_capacity=20,
            is_active=True,
        )
        self.product.categories.add(self.category)

    def test_returns_capacity_default(self) -> None:
        data = self._get_dag()
        p = self._find_product_in_response(data, self.product.pk)
        self.assertIsNotNone(p)
        self.assertEqual(p["capacity"], 20)  # type: ignore[index]
        self.assertEqual(p["capacity_source"], "default")  # type: ignore[index]

    def test_returns_capacity_override(self) -> None:
        DailyCapacityOverride.objects.create(
            product=self.product, date=DAY, capacity=5, tenant=self.tenant
        )
        data = self._get_dag()
        p = self._find_product_in_response(data, self.product.pk)
        self.assertEqual(p["capacity"], 5)  # type: ignore[index]
        self.assertEqual(p["capacity_source"], "override")  # type: ignore[index]

    def test_returns_available(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=DAY,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=14,
            unit_price=Decimal("1.00"),
            total_price=Decimal("14.00"),
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("1.26"),
        )
        data = self._get_dag()
        p = self._find_product_in_response(data, self.product.pk)
        self.assertEqual(p["available"], 6)  # type: ignore[index]


class DagApiCapacityPostTests(_DagApiMixin, MadeFlowTestCase):
    """Tests for POST dag-API capacity overrides."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.production_lead_days = 0
        self.tenant.save(update_fields=["production_lead_days"])
        self.category = ProductCategory.objects.create(
            name="Brood", tenant=self.tenant, slug="brood", display_order=1
        )
        self.product = Product.objects.create(
            name="Desembrood",
            tenant=self.tenant,
            daily_capacity=20,
            is_active=True,
        )
        self.product.categories.add(self.category)

    def test_post_creates_override(self) -> None:
        self._post_dag(
            products=[],
            capacity_overrides=[{"product_id": self.product.pk, "capacity": 10}],
        )
        override = DailyCapacityOverride.objects.get(
            product=self.product, date=DAY, tenant=self.tenant
        )
        self.assertEqual(override.capacity, 10)

    def test_post_null_deletes_override(self) -> None:
        DailyCapacityOverride.objects.create(
            product=self.product, date=DAY, capacity=5, tenant=self.tenant
        )
        self._post_dag(
            products=[],
            capacity_overrides=[{"product_id": self.product.pk, "capacity": None}],
        )
        self.assertFalse(
            DailyCapacityOverride.objects.filter(product=self.product, date=DAY).exists()
        )

    def test_post_variant_saves_at_capacity_root(self) -> None:
        variant = Product.objects.create(
            name="Desembrood groot",
            tenant=self.tenant,
            parent=self.product,
        )
        self._post_dag(
            products=[],
            capacity_overrides=[{"product_id": variant.pk, "capacity": 8}],
        )
        # Should be saved on the parent (capacity_root)
        override = DailyCapacityOverride.objects.get(
            product=self.product, date=DAY, tenant=self.tenant
        )
        self.assertEqual(override.capacity, 8)


class DagApiOverrideOnlyRegressionTests(_DagApiMixin, MadeFlowTestCase):
    """Regressie 'cijfer verdwijnt': override zonder vaste daglimiet moet terugkomen.

    Voor COMMIT_1 (bulk-fix) antwoordde de dag-API capacity=None voor een product
    met alleen een override, waarna de matrix-JS het net ingetypte cijfer leegveegde.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.production_lead_days = 0
        self.tenant.save(update_fields=["production_lead_days"])
        self.category = ProductCategory.objects.create(
            name="Brood", tenant=self.tenant, slug="brood", display_order=1
        )
        self.product = Product.objects.create(name="Desembrood", tenant=self.tenant, is_active=True)
        self.product.categories.add(self.category)

    def test_post_override_without_daily_capacity_echoes_override(self) -> None:
        """POST-respons van dezelfde call bevat de override als capacity."""
        data = self._post_dag(
            products=[],
            capacity_overrides=[{"product_id": self.product.pk, "capacity": 10}],
        )
        p = self._find_product_in_response(data, self.product.pk)
        self.assertIsNotNone(p)
        self.assertEqual(p["capacity"], 10)  # type: ignore[index]
        self.assertEqual(p["capacity_source"], "override")  # type: ignore[index]

    def test_override_zero_returns_capacity_and_available_zero(self) -> None:
        """Nul is een aantal: override 0 komt terug als capacity 0, available 0."""
        data = self._post_dag(
            products=[],
            capacity_overrides=[{"product_id": self.product.pk, "capacity": 0}],
        )
        p = self._find_product_in_response(data, self.product.pk)
        self.assertEqual(p["capacity"], 0)  # type: ignore[index]
        self.assertEqual(p["available"], 0)  # type: ignore[index]
        self.assertEqual(p["capacity_source"], "override")  # type: ignore[index]


class DagApiVariantOverrideMarkTests(_DagApiMixin, MadeFlowTestCase):
    """Variant-rij behoudt de override-markering (override leeft op de capacity_root)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.production_lead_days = 0
        self.tenant.save(update_fields=["production_lead_days"])
        self.category = ProductCategory.objects.create(
            name="Brood", tenant=self.tenant, slug="brood", display_order=1
        )
        self.parent = Product.objects.create(
            name="Desembrood", tenant=self.tenant, daily_capacity=20, is_active=True
        )
        self.variant = Product.objects.create(
            name="Desembrood groot", tenant=self.tenant, parent=self.parent, is_active=True
        )
        self.variant.categories.add(self.category)

    def test_variant_row_marked_as_override(self) -> None:
        """Override gezet via de variant: de dag-respons markeert de variant-rij."""
        data = self._post_dag(
            products=[],
            capacity_overrides=[{"product_id": self.variant.pk, "capacity": 8}],
        )
        p = self._find_product_in_response(data, self.variant.pk)
        self.assertIsNotNone(p)
        self.assertEqual(p["capacity"], 8)  # type: ignore[index]
        self.assertEqual(p["capacity_source"], "override")  # type: ignore[index]


class DagApiTenantIsolationTests(_DagApiMixin, TwoTenantTestCase):
    """Tenant isolation for capacity overrides."""

    def test_override_scoped_to_tenant(self) -> None:
        cat = ProductCategory.objects.create(name="Brood", tenant=self.tenant)
        product = Product.objects.create(
            name="Brood", tenant=self.tenant, daily_capacity=20, is_active=True
        )
        product.categories.add(cat)

        other_product = Product.objects.create(
            name="Brood", tenant=self.other_tenant, daily_capacity=15
        )
        DailyCapacityOverride.objects.create(
            product=other_product, date=DAY, capacity=1, tenant=self.other_tenant
        )

        data = self._get_dag()
        p = self._find_product_in_response(data, product.pk)
        # Our product should show default capacity, not the other tenant's override
        self.assertEqual(p["capacity"], 20)  # type: ignore[index]
        self.assertEqual(p["capacity_source"], "default")  # type: ignore[index]


class DagApiCapacityLeadTests(_DagApiMixin, MadeFlowTestCase):
    """production_lead_days=1: cap/override verankerd op de OPHAALDAG (bakdag + 1)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.production_lead_days = 1
        self.tenant.save(update_fields=["production_lead_days"])
        self.category = ProductCategory.objects.create(
            name="Brood", tenant=self.tenant, slug="brood", display_order=1
        )
        self.product = Product.objects.create(
            name="Desembrood", tenant=self.tenant, daily_capacity=20, is_active=True
        )
        self.product.categories.add(self.category)

    def _order_on(self, pickup_date: date, qty: int) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=pickup_date,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=qty,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1.00") * qty,
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("0.09") * qty,
        )

    def test_post_override_lands_on_pickup_day(self) -> None:
        """POST op de bakdag (DAY) schrijft de override op DAY+1 (ophaaldag)."""
        self._post_dag(
            products=[],
            capacity_overrides=[{"product_id": self.product.pk, "capacity": 5}],
        )
        self.assertTrue(
            DailyCapacityOverride.objects.filter(
                product=self.product, date=PICKUP_DAY, tenant=self.tenant
            ).exists()
        )
        self.assertFalse(
            DailyCapacityOverride.objects.filter(
                product=self.product, date=DAY, tenant=self.tenant
            ).exists()
        )

    def test_post_null_deletes_override_on_pickup_day(self) -> None:
        DailyCapacityOverride.objects.create(
            product=self.product, date=PICKUP_DAY, capacity=5, tenant=self.tenant
        )
        self._post_dag(
            products=[],
            capacity_overrides=[{"product_id": self.product.pk, "capacity": None}],
        )
        self.assertFalse(
            DailyCapacityOverride.objects.filter(product=self.product, date=PICKUP_DAY).exists()
        )

    def test_get_override_on_pickup_day_shown_for_bakdag(self) -> None:
        """Een override op de ophaaldag verschijnt in de bakdag-respons."""
        DailyCapacityOverride.objects.create(
            product=self.product, date=PICKUP_DAY, capacity=5, tenant=self.tenant
        )
        data = self._get_dag()
        p = self._find_product_in_response(data, self.product.pk)
        self.assertEqual(p["capacity"], 5)  # type: ignore[index]
        self.assertEqual(p["capacity_source"], "override")  # type: ignore[index]

    def test_available_uses_pickup_day_orders(self) -> None:
        """Available rekent met orders op de ophaaldag (DAY+1), niet de bakdag."""
        self._order_on(PICKUP_DAY, 14)
        data = self._get_dag()
        p = self._find_product_in_response(data, self.product.pk)
        self.assertEqual(p["available"], 6)  # type: ignore[index]

    def test_order_on_bakdag_not_counted(self) -> None:
        """Een order op de bakdag zelf telt NIET mee voor de cap (verkeerde dag)."""
        self._order_on(DAY, 14)
        data = self._get_dag()
        p = self._find_product_in_response(data, self.product.pk)
        self.assertEqual(p["available"], 20)  # type: ignore[index]


class DagApiCapacityLeadZeroRegressionTests(_DagApiMixin, MadeFlowTestCase):
    """Regressie: lead 0 -> cap/override op de bakdag zelf (ongewijzigd gedrag)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.production_lead_days = 0
        self.tenant.save(update_fields=["production_lead_days"])
        self.category = ProductCategory.objects.create(
            name="Brood", tenant=self.tenant, slug="brood", display_order=1
        )
        self.product = Product.objects.create(
            name="Desembrood", tenant=self.tenant, daily_capacity=20, is_active=True
        )
        self.product.categories.add(self.category)

    def test_post_override_lands_on_production_date(self) -> None:
        self._post_dag(
            products=[],
            capacity_overrides=[{"product_id": self.product.pk, "capacity": 5}],
        )
        self.assertTrue(
            DailyCapacityOverride.objects.filter(
                product=self.product, date=DAY, tenant=self.tenant
            ).exists()
        )
