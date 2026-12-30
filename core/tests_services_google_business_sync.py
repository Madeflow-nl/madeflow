"""Tests voor `blocked_dates_to_special_hours`: extra open dagen naar specialHours.

De sync- en inline-tests staan in `core/tests_google_business_sync.py`.
"""

from __future__ import annotations

from datetime import date

from core.services.google_business_sync import blocked_dates_to_special_hours
from core.test_base import MadeFlowTestCase

DEC23 = {"year": 2026, "month": 12, "day": 23}
OPEN_DEC23 = {
    "startDate": DEC23,
    "openTime": {"hours": 8, "minutes": 0},
    "endDate": DEC23,
    "closeTime": {"hours": 13, "minutes": 0},
}


class ExtraOpenDayConversionTests(MadeFlowTestCase):
    """extra_open_days -> open specialHourPeriods; sluiting wint."""

    def test_extra_dag_wordt_open_period_gesorteerd_tussen_sluitingen(self) -> None:
        payload = blocked_dates_to_special_hours(
            {date(2026, 12, 25): "Kerst"},
            {date(2026, 12, 23): {"from": "08:00", "until": "13:00"}},
        )
        self.assertEqual(
            payload["specialHourPeriods"],
            [OPEN_DEC23, {"startDate": {"year": 2026, "month": 12, "day": 25}, "closed": True}],
        )

    def test_sluiting_wint_van_extra_dag(self) -> None:
        payload = blocked_dates_to_special_hours(
            {date(2026, 12, 23): "Dicht"},
            {date(2026, 12, 23): {"from": "08:00", "until": "13:00"}},
        )
        self.assertEqual(payload["specialHourPeriods"], [{"startDate": DEC23, "closed": True}])

    def test_extra_dag_met_ongeldige_tijd_valt_weg(self) -> None:
        payload = blocked_dates_to_special_hours(
            {}, {date(2026, 12, 23): {"from": "acht", "until": "13:00"}}
        )
        self.assertEqual(payload["specialHourPeriods"], [])

    def test_zonder_extra_dagen_ongewijzigd_gedrag(self) -> None:
        payload = blocked_dates_to_special_hours({date(2026, 12, 23): "Dicht"})
        self.assertEqual(payload["specialHourPeriods"], [{"startDate": DEC23, "closed": True}])
