"""Tests voor pure date-helpers in recurring_orders.schedule_helpers."""

from __future__ import annotations

from datetime import date

from django.test import SimpleTestCase

from recurring_orders.schedule_helpers import calculate_next_run_date, first_run_after


class WeeklyTests(SimpleTestCase):
    def test_weekly_from_tuesday(self) -> None:
        result = calculate_next_run_date(
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 5, 12),
        )
        self.assertEqual(result, date(2026, 5, 19))

    def test_weekly_year_boundary(self) -> None:
        result = calculate_next_run_date(
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 12, 30),
        )
        self.assertEqual(result, date(2027, 1, 6))


class BiweeklyTests(SimpleTestCase):
    def test_biweekly_basic(self) -> None:
        result = calculate_next_run_date(
            frequency="biweekly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 5, 12),
        )
        self.assertEqual(result, date(2026, 5, 26))


class MonthlyTests(SimpleTestCase):
    def test_monthly_basic(self) -> None:
        result = calculate_next_run_date(
            frequency="monthly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 5, 12),
        )
        self.assertEqual(result, date(2026, 6, 12))

    def test_monthly_year_boundary(self) -> None:
        result = calculate_next_run_date(
            frequency="monthly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 12, 15),
        )
        self.assertEqual(result, date(2027, 1, 15))

    def test_monthly_clamp_31_to_february_non_leap(self) -> None:
        result = calculate_next_run_date(
            frequency="monthly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 1, 31),
        )
        self.assertEqual(result, date(2026, 2, 28))

    def test_monthly_clamp_31_to_february_leap_year(self) -> None:
        result = calculate_next_run_date(
            frequency="monthly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2028, 1, 31),
        )
        self.assertEqual(result, date(2028, 2, 29))

    def test_monthly_leap_day_to_march(self) -> None:
        result = calculate_next_run_date(
            frequency="monthly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2028, 2, 29),
        )
        self.assertEqual(result, date(2028, 3, 29))

    def test_monthly_clamp_30_to_february(self) -> None:
        result = calculate_next_run_date(
            frequency="monthly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 1, 30),
        )
        self.assertEqual(result, date(2026, 2, 28))


class SpecificWeekdaysTests(SimpleTestCase):
    def test_tuesday_with_mask_monday_thursday(self) -> None:
        # 2026-05-12 = dinsdag, mask = [ma=0, do=3] -> eerstvolgende donderdag
        result = calculate_next_run_date(
            frequency="specific_weekdays",
            weekday_mask=[0, 3],
            interval_days=None,
            from_date=date(2026, 5, 12),
        )
        self.assertEqual(result, date(2026, 5, 14))

    def test_thursday_with_mask_monday_thursday_skips_today(self) -> None:
        # 2026-05-14 = donderdag, mask = [ma=0, do=3] -> NIET vandaag, volgende = ma
        result = calculate_next_run_date(
            frequency="specific_weekdays",
            weekday_mask=[0, 3],
            interval_days=None,
            from_date=date(2026, 5, 14),
        )
        self.assertEqual(result, date(2026, 5, 18))

    def test_sunday_only_mask_from_sunday(self) -> None:
        # 2026-05-17 = zondag, mask = [zo=6] -> +7d naar volgende zondag
        result = calculate_next_run_date(
            frequency="specific_weekdays",
            weekday_mask=[6],
            interval_days=None,
            from_date=date(2026, 5, 17),
        )
        self.assertEqual(result, date(2026, 5, 24))

    def test_mask_all_weekdays(self) -> None:
        # mask = elke dag van de week -> volgende dag
        result = calculate_next_run_date(
            frequency="specific_weekdays",
            weekday_mask=[0, 1, 2, 3, 4, 5, 6],
            interval_days=None,
            from_date=date(2026, 5, 12),
        )
        self.assertEqual(result, date(2026, 5, 13))


class CustomIntervalTests(SimpleTestCase):
    def test_interval_10_days(self) -> None:
        result = calculate_next_run_date(
            frequency="custom_interval",
            weekday_mask=[],
            interval_days=10,
            from_date=date(2026, 5, 12),
        )
        self.assertEqual(result, date(2026, 5, 22))

    def test_interval_1_day(self) -> None:
        result = calculate_next_run_date(
            frequency="custom_interval",
            weekday_mask=[],
            interval_days=1,
            from_date=date(2026, 5, 12),
        )
        self.assertEqual(result, date(2026, 5, 13))

    def test_interval_365_days(self) -> None:
        result = calculate_next_run_date(
            frequency="custom_interval",
            weekday_mask=[],
            interval_days=365,
            from_date=date(2026, 5, 12),
        )
        self.assertEqual(result, date(2027, 5, 12))


class InvalidInputTests(SimpleTestCase):
    def test_unknown_frequency_raises(self) -> None:
        with self.assertRaises(ValueError):
            calculate_next_run_date(
                frequency="never",
                weekday_mask=[],
                interval_days=None,
                from_date=date(2026, 5, 12),
            )

    def test_specific_weekdays_empty_mask_raises(self) -> None:
        with self.assertRaises(ValueError):
            calculate_next_run_date(
                frequency="specific_weekdays",
                weekday_mask=[],
                interval_days=None,
                from_date=date(2026, 5, 12),
            )

    def test_specific_weekdays_invalid_weekday_raises(self) -> None:
        with self.assertRaises(ValueError):
            calculate_next_run_date(
                frequency="specific_weekdays",
                weekday_mask=[7],
                interval_days=None,
                from_date=date(2026, 5, 12),
            )

    def test_custom_interval_missing_days_raises(self) -> None:
        with self.assertRaises(ValueError):
            calculate_next_run_date(
                frequency="custom_interval",
                weekday_mask=[],
                interval_days=None,
                from_date=date(2026, 5, 12),
            )

    def test_custom_interval_zero_raises(self) -> None:
        with self.assertRaises(ValueError):
            calculate_next_run_date(
                frequency="custom_interval",
                weekday_mask=[],
                interval_days=0,
                from_date=date(2026, 5, 12),
            )


class ReturnTypeTests(SimpleTestCase):
    def test_returns_date_not_datetime(self) -> None:
        result = calculate_next_run_date(
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 5, 12),
        )
        self.assertIsInstance(result, date)
        # date is parent van datetime, dus check expliciet dat het GEEN datetime is
        from datetime import datetime as _dt

        self.assertNotIsInstance(result, _dt)


class FirstRunAfterTests(SimpleTestCase):
    def test_weekly_first_run_strictly_after_until(self) -> None:
        # Afhaal elke dinsdag; pauze tot en met wo 24 jun 2026.
        result = first_run_after(
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 6, 16),  # dinsdag
            until_date=date(2026, 6, 24),  # woensdag
        )
        self.assertEqual(result, date(2026, 6, 30))  # eerstvolgende dinsdag na 24 jun

    def test_biweekly_first_run_after(self) -> None:
        result = first_run_after(
            frequency="biweekly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 6, 2),
            until_date=date(2026, 6, 20),
        )
        self.assertEqual(result, date(2026, 6, 30))  # 2 -> 16 -> 30 jun

    def test_monthly_first_run_after(self) -> None:
        result = first_run_after(
            frequency="monthly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 5, 12),
            until_date=date(2026, 7, 1),
        )
        self.assertEqual(result, date(2026, 7, 12))  # 12 mei -> 12 jun -> 12 jul

    def test_specific_weekdays_first_run_after(self) -> None:
        # Mask ma+do; pauze tot en met vr 26 jun 2026.
        result = first_run_after(
            frequency="specific_weekdays",
            weekday_mask=[0, 3],
            interval_days=None,
            from_date=date(2026, 6, 22),  # maandag
            until_date=date(2026, 6, 26),  # vrijdag
        )
        self.assertEqual(result, date(2026, 6, 29))  # eerstvolgende maandag na 26 jun

    def test_custom_interval_first_run_after(self) -> None:
        result = first_run_after(
            frequency="custom_interval",
            weekday_mask=[],
            interval_days=10,
            from_date=date(2026, 6, 1),
            until_date=date(2026, 6, 25),
        )
        self.assertEqual(result, date(2026, 7, 1))  # 1 -> 11 -> 21 jun -> 1 jul

    def test_until_on_pickup_day_falls_in_pause(self) -> None:
        # "tot en met": until_date valt precies op een afhaaldag -> die dag
        # zit in de pauze, resultaat is de vólgende afhaal.
        result = first_run_after(
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 6, 16),
            until_date=date(2026, 6, 23),  # precies een afhaaldag (16 + 7)
        )
        self.assertEqual(result, date(2026, 6, 30))

    def test_from_date_already_after_until_returns_from_date(self) -> None:
        # from_date ligt al na de pauze -> ongewijzigd teruggeven.
        result = first_run_after(
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            from_date=date(2026, 6, 30),
            until_date=date(2026, 6, 23),
        )
        self.assertEqual(result, date(2026, 6, 30))

    def test_iteration_cap_raises_on_absurd_pause(self) -> None:
        # Dag-interval met een pauze van jaren raakt de cap en faalt luid.
        with self.assertRaises(ValueError):
            first_run_after(
                frequency="custom_interval",
                weekday_mask=[],
                interval_days=1,
                from_date=date(2026, 1, 1),
                until_date=date(2030, 1, 1),
            )
