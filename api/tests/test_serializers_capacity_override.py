"""Tests voor het capacity-override endpoint (CapacityOverrideSerializer).

PUT zet de dag-override op fulfilment-datum, DELETE wist 'm; beide via de
gedeelde service (zelfde rij als de matrix-dag-POST). Vaste datums.
"""

from __future__ import annotations

import json
from datetime import date

from django.contrib.auth.models import User
from rest_framework.response import Response
from rest_framework.test import APIClient

from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import DailyCapacityOverride, Product

DAY = date(2026, 4, 15)


def _override_url(pk: int, query: str = "") -> str:
    return f"/api/products/manage/{pk}/capacity-override/{query}"


class CapacityOverrideEndpointTests(MadeFlowTestCase):
    """PUT/DELETE /api/products/manage/<pk>/capacity-override/."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        self.product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=20)

    def _put(self, pk: int, body: dict[str, object]) -> Response:
        return self.api.put(_override_url(pk), data=body, format="json")

    def _row(self) -> int | None:
        return (
            DailyCapacityOverride.objects.filter(product=self.product, date=DAY, tenant=self.tenant)
            .values_list("capacity", flat=True)
            .first()
        )

    def test_put_sets_override_and_returns_breakdown(self) -> None:
        resp = self._put(self.product.pk, {"date": DAY.isoformat(), "capacity": 15})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._row(), 15)
        data = resp.json()
        override_layer = next(layer for layer in data["layers"] if layer["kind"] == "day_override")
        self.assertEqual(override_layer["capacity"], 15)

    def test_put_null_capacity_clears_override(self) -> None:
        self._put(self.product.pk, {"date": DAY.isoformat(), "capacity": 15})
        resp = self._put(self.product.pk, {"date": DAY.isoformat(), "capacity": None})
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(self._row())

    def test_delete_clears_override(self) -> None:
        self._put(self.product.pk, {"date": DAY.isoformat(), "capacity": 15})
        resp = self.api.delete(_override_url(self.product.pk, f"?date={DAY.isoformat()}"))
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(self._row())

    def test_negative_capacity_returns_400(self) -> None:
        resp = self._put(self.product.pk, {"date": DAY.isoformat(), "capacity": -1})
        self.assertEqual(resp.status_code, 400)
        self.assertIsNone(self._row())

    def test_text_capacity_returns_400(self) -> None:
        resp = self._put(self.product.pk, {"date": DAY.isoformat(), "capacity": "veel"})
        self.assertEqual(resp.status_code, 400)

    def test_missing_date_returns_400(self) -> None:
        resp = self._put(self.product.pk, {"capacity": 15})
        self.assertEqual(resp.status_code, 400)

    def test_role_below_baker_returns_403(self) -> None:
        cashier = User.objects.create_user(username="kassa", password="testpass123")
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        api = APIClient()
        api.force_authenticate(user=cashier)
        resp = api.put(
            _override_url(self.product.pk),
            data={"date": DAY.isoformat(), "capacity": 15},
            format="json",
        )
        self.assertEqual(resp.status_code, 403)
        self.assertIsNone(self._row())

    def test_matrix_post_and_modal_endpoint_share_one_row(self) -> None:
        """De matrix-dag-POST en dit endpoint schrijven dezelfde override-rij."""
        # Modal-endpoint zet 15 op de fulfilment-datum
        self._put(self.product.pk, {"date": DAY.isoformat(), "capacity": 15})
        # Matrix-dag-POST (lead 0: bakdag == ophaaldag) overschrijft naar 8
        self.tenant.production_lead_days = 0
        self.tenant.save(update_fields=["production_lead_days"])
        self.client.post(
            f"/production/api/dag/{DAY.isoformat()}/",
            data=json.dumps(
                {
                    "products": [],
                    "capacity_overrides": [{"product_id": self.product.pk, "capacity": 8}],
                }
            ),
            content_type="application/json",
        )
        rows = DailyCapacityOverride.objects.filter(
            product=self.product, date=DAY, tenant=self.tenant
        )
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.first().capacity, 8)  # type: ignore[union-attr]


class CapacityOverrideTenantIsolationTests(TwoTenantTestCase):
    """Cross-tenant product-id: 404, geen rij geschreven."""

    def test_other_tenant_product_returns_404(self) -> None:
        other_product = Product.objects.create(name="Brood", tenant=self.other_tenant)
        api = APIClient()
        api.force_authenticate(user=self.user)
        resp = api.put(
            _override_url(other_product.pk),
            data={"date": DAY.isoformat(), "capacity": 5},
            format="json",
        )
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(DailyCapacityOverride.objects.filter(product=other_product).exists())
