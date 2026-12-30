"""De capaciteits-serializers in hun eigen module (afgesplitst uit product_mgmt, ADR-0007)."""

from __future__ import annotations

from datetime import date

from api.serializers import product_capacity, product_mgmt
from api.serializers.product_capacity import PeriodCapacityLimitSerializer
from core.test_base import MadeFlowTestCase


class PeriodCapacityLimitSerializerTests(MadeFlowTestCase):
    def test_geldige_periode(self) -> None:
        s = PeriodCapacityLimitSerializer(
            data={"start_date": date(2026, 12, 1), "end_date": date(2026, 12, 3), "capacity": 0}
        )
        self.assertTrue(s.is_valid(), s.errors)

    def test_einde_voor_begin_geweigerd(self) -> None:
        s = PeriodCapacityLimitSerializer(
            data={"start_date": date(2026, 12, 3), "end_date": date(2026, 12, 1), "capacity": 5}
        )
        self.assertFalse(s.is_valid())
        self.assertIn("end_date", s.errors)

    def test_product_mgmt_geeft_ze_door(self) -> None:
        for naam in (
            "CapacityBreakdownQuerySerializer",
            "CapacityBreakdownSerializer",
            "CapacityLayerSerializer",
            "CapacityOverrideSerializer",
            "DailyCapacityOverrideSerializer",
            "PeriodCapacityLimitSerializer",
            "PoolBakSerializer",
            "PoolDetailSerializer",
        ):
            self.assertIs(getattr(product_mgmt, naam), getattr(product_capacity, naam))
