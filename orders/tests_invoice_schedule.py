"""Tests for orders.services.invoice_schedule helpers."""

from __future__ import annotations

from datetime import date

from django.test import TestCase

from orders.services.invoice_schedule import (
    calculate_next_invoice_date,
    get_invoice_period_start,
)


class CalculateNextInvoiceDateWeeklyTests(TestCase):
    def test_weekly_next_monday_from_wednesday(self) -> None:
        # 2026-03-18 is woensdag, invoice_day_of_week=0 (maandag)
        result = calculate_next_invoice_date("weekly", 0, from_date=date(2026, 3, 18))
        self.assertEqual(result, date(2026, 3, 23))

    def test_weekly_same_day_goes_to_next_week(self) -> None:
        # 2026-03-16 is maandag, invoice_day_of_week=0 (maandag) -> volgende maandag
        result = calculate_next_invoice_date("weekly", 0, from_date=date(2026, 3, 16))
        self.assertEqual(result, date(2026, 3, 23))

    def test_weekly_friday_from_monday(self) -> None:
        # 2026-03-16 is maandag, invoice_day_of_week=4 (vrijdag)
        result = calculate_next_invoice_date("weekly", 4, from_date=date(2026, 3, 16))
        self.assertEqual(result, date(2026, 3, 20))

    def test_weekly_year_boundary(self) -> None:
        # 2026-12-30 is woensdag, invoice_day_of_week=0 (maandag) -> 2027-01-04 (maandag)
        result = calculate_next_invoice_date("weekly", 0, from_date=date(2026, 12, 30))
        self.assertEqual(result, date(2027, 1, 4))


class CalculateNextInvoiceDateBiweeklyTests(TestCase):
    def test_biweekly_from_wednesday(self) -> None:
        # 2026-03-18 is woensdag, invoice_day_of_week=0 (maandag)
        # Eerstvolgende maandag = 2026-03-23, + 1 week = 2026-03-30
        result = calculate_next_invoice_date("biweekly", 0, from_date=date(2026, 3, 18))
        self.assertEqual(result, date(2026, 3, 30))

    def test_biweekly_same_day_goes_to_two_weeks(self) -> None:
        # 2026-03-16 is maandag, invoice_day_of_week=0 -> 23 + 7 = 30
        result = calculate_next_invoice_date("biweekly", 0, from_date=date(2026, 3, 16))
        self.assertEqual(result, date(2026, 3, 30))


class CalculateNextInvoiceDateMonthlyTests(TestCase):
    def test_monthly_mid_month(self) -> None:
        result = calculate_next_invoice_date("monthly", 0, from_date=date(2026, 3, 15))
        self.assertEqual(result, date(2026, 4, 1))

    def test_monthly_first_of_month_goes_to_next(self) -> None:
        result = calculate_next_invoice_date("monthly", 0, from_date=date(2026, 3, 1))
        self.assertEqual(result, date(2026, 4, 1))

    def test_monthly_december_to_january(self) -> None:
        result = calculate_next_invoice_date("monthly", 0, from_date=date(2026, 12, 15))
        self.assertEqual(result, date(2027, 1, 1))

    def test_monthly_december_first_to_january(self) -> None:
        result = calculate_next_invoice_date("monthly", 0, from_date=date(2026, 12, 1))
        self.assertEqual(result, date(2027, 1, 1))


class CalculateNextInvoiceDateManualTests(TestCase):
    def test_manual_returns_none(self) -> None:
        result = calculate_next_invoice_date("manual", 0, from_date=date(2026, 3, 15))
        self.assertIsNone(result)


class GetInvoicePeriodStartTests(TestCase):
    def test_with_last_invoiced_at(self) -> None:
        last = date(2026, 3, 1)
        result = get_invoice_period_start("weekly", date(2026, 3, 8), last_invoiced_at=last)
        self.assertEqual(result, last)

    def test_weekly_without_last_invoiced(self) -> None:
        result = get_invoice_period_start("weekly", date(2026, 3, 16))
        self.assertEqual(result, date(2026, 3, 9))

    def test_biweekly_without_last_invoiced(self) -> None:
        result = get_invoice_period_start("biweekly", date(2026, 3, 16))
        self.assertEqual(result, date(2026, 3, 2))

    def test_monthly_without_last_invoiced(self) -> None:
        result = get_invoice_period_start("monthly", date(2026, 4, 1))
        self.assertEqual(result, date(2026, 3, 1))

    def test_monthly_january_to_december(self) -> None:
        result = get_invoice_period_start("monthly", date(2026, 1, 1))
        self.assertEqual(result, date(2025, 12, 1))

    def test_monthly_march_to_february_non_leap(self) -> None:
        # 2026 is geen schrikkeljaar, feb heeft 28 dagen
        result = get_invoice_period_start("monthly", date(2026, 3, 31))
        self.assertEqual(result, date(2026, 2, 28))

    def test_monthly_march_to_february_leap(self) -> None:
        # 2028 is schrikkeljaar, feb heeft 29 dagen
        result = get_invoice_period_start("monthly", date(2028, 3, 31))
        self.assertEqual(result, date(2028, 2, 29))
