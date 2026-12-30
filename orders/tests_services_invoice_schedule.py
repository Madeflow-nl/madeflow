"""Tests voor advance_invoice_date (volg-mijn-datum-doortelling).

Pure date-math: bare TestCase met expliciete datums (geen DB, geen live klok,
dus geen determinisme-issue). Anders dan calculate_next_invoice_date ankert
advance_invoice_date NIET op de tenant-factuurdag maar telt het interval op
vanaf de gegeven datum.

Aparte tests_services*-bestand: de service-test-coverage-gate eist die naam voor
nieuwe publieke functies in orders/services/ (calculate_next_invoice_date staat
in tests_invoice_schedule.py, grandfathered).
"""

from __future__ import annotations

from datetime import date

from django.test import TestCase

from orders.services.invoice_schedule import advance_invoice_date


class AdvanceInvoiceDateTests(TestCase):
    def test_weekly_plus_one_week(self) -> None:
        self.assertEqual(advance_invoice_date("weekly", date(2026, 6, 20)), date(2026, 6, 27))

    def test_biweekly_plus_two_weeks(self) -> None:
        self.assertEqual(advance_invoice_date("biweekly", date(2026, 6, 20)), date(2026, 7, 4))

    def test_monthly_same_day_next_month(self) -> None:
        self.assertEqual(advance_invoice_date("monthly", date(2026, 6, 10)), date(2026, 7, 10))

    def test_monthly_clamp_31_jan_to_28_feb_non_leap(self) -> None:
        self.assertEqual(advance_invoice_date("monthly", date(2026, 1, 31)), date(2026, 2, 28))

    def test_monthly_clamp_31_jan_to_29_feb_leap(self) -> None:
        # 2028 is een schrikkeljaar
        self.assertEqual(advance_invoice_date("monthly", date(2028, 1, 31)), date(2028, 2, 29))

    def test_monthly_clamp_31_mar_to_30_apr(self) -> None:
        self.assertEqual(advance_invoice_date("monthly", date(2026, 3, 31)), date(2026, 4, 30))

    def test_monthly_december_to_january(self) -> None:
        self.assertEqual(advance_invoice_date("monthly", date(2026, 12, 15)), date(2027, 1, 15))

    def test_weekly_year_boundary(self) -> None:
        self.assertEqual(advance_invoice_date("weekly", date(2026, 12, 29)), date(2027, 1, 5))

    def test_manual_returns_none(self) -> None:
        self.assertIsNone(advance_invoice_date("manual", date(2026, 6, 20)))

    def test_unknown_frequency_returns_none(self) -> None:
        self.assertIsNone(advance_invoice_date("kwartaal", date(2026, 6, 20)))
