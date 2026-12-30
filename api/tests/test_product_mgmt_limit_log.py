"""Activity-log op het product-PATCH-pad voor limiet-velden.

Het PATCH-pad schreef alleen ProductChangeLog; elke limiet-wijziging
(daily/weekly/period) hoort ook in het activity-log (zelfde action als de
dag-override-service: capacity_limit_updated). Plus: de vaste daglimiet en de
dag-override schrijven aantoonbaar verschillende dingen.
"""

from __future__ import annotations

from datetime import date

from rest_framework.test import APIClient

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from products.models import DailyCapacityOverride, PeriodCapacityLimit, Product

DAY = date(2026, 4, 15)


class ProductPatchLimitLogTests(MadeFlowTestCase):
    """PATCH /api/products/manage/<pk>/ logt limiet-wijzigingen."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        self.product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=20)
        self.url = f"/api/products/manage/{self.product.pk}/"

    def _log_entries(self) -> list[ActivityLog]:
        return list(ActivityLog.objects.filter(tenant=self.tenant, action="capacity_limit_updated"))

    def test_patch_daily_capacity_logs(self) -> None:
        resp = self.api.patch(self.url, {"daily_capacity": 12}, format="json")
        self.assertEqual(resp.status_code, 200)
        entries = self._log_entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].changes["daily_capacity"], {"old": 20, "new": 12})

    def test_patch_weekly_capacity_logs(self) -> None:
        resp = self.api.patch(self.url, {"weekly_capacity": 40}, format="json")
        self.assertEqual(resp.status_code, 200)
        entries = self._log_entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].changes["weekly_capacity"], {"old": None, "new": 40})

    def test_patch_period_limits_logs(self) -> None:
        resp = self.api.patch(
            self.url,
            {
                "period_limits": [
                    {"start_date": "2026-04-13", "end_date": "2026-04-19", "capacity": 30}
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        entries = self._log_entries()
        self.assertEqual(len(entries), 1)
        self.assertIn("period_limits", entries[0].changes)

    def test_patch_without_limit_change_logs_nothing(self) -> None:
        resp = self.api.patch(self.url, {"name": "Nieuw brood"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._log_entries(), [])

    def test_patch_daily_does_not_touch_override(self) -> None:
        """Vaste daglimiet wijzigen raakt de dag-override niet (twee lagen)."""
        DailyCapacityOverride.objects.create(
            product=self.product, date=DAY, capacity=15, tenant=self.tenant
        )
        self.api.patch(self.url, {"daily_capacity": 8}, format="json")
        override = DailyCapacityOverride.objects.get(product=self.product, date=DAY)
        self.assertEqual(override.capacity, 15)
        self.product.refresh_from_db()
        self.assertEqual(self.product.daily_capacity, 8)

    def test_override_put_does_not_touch_daily(self) -> None:
        """Dag-override zetten raakt de vaste daglimiet niet (andersom)."""
        resp = self.api.put(
            f"/api/products/manage/{self.product.pk}/capacity-override/",
            {"date": DAY.isoformat(), "capacity": 3},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.product.refresh_from_db()
        self.assertEqual(self.product.daily_capacity, 20)
        self.assertEqual(
            DailyCapacityOverride.objects.get(product=self.product, date=DAY).capacity, 3
        )

    def test_period_sync_delete_logged(self) -> None:
        """Een periode-rij weglaten (= verwijderen) verschijnt ook in het log."""
        PeriodCapacityLimit.objects.create(
            product=self.product,
            start_date=date(2026, 4, 13),
            end_date=date(2026, 4, 19),
            capacity=30,
            tenant=self.tenant,
        )
        resp = self.api.patch(self.url, {"period_limits": []}, format="json")
        self.assertEqual(resp.status_code, 200)
        entries = self._log_entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].changes["period_limits"]["new"], [])
