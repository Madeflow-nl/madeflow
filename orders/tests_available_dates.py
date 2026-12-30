"""Tests for available dates service."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from announcements.models import Announcement
from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation
from orders.services.available_dates import get_available_dates, is_pickup_date_available


class AvailableDatesServiceTests(TestCase):
    """Tests for get_available_dates function."""

    def _mock_localtime(self, hour: int, minute: int = 0) -> datetime:
        """Create a mock datetime for testing."""
        return datetime(2026, 2, 10, hour, minute, tzinfo=timezone.get_current_timezone())

    def test_no_cutoff_returns_from_tomorrow(self) -> None:
        """With no cutoff, returns 90 dates starting from tomorrow."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(15, 0)  # 15:00

            dates = get_available_dates(cutoff_time=None)

            self.assertEqual(len(dates), 90)
            self.assertEqual(dates[0], date(2026, 2, 11))  # Tomorrow

    def test_before_cutoff_includes_tomorrow(self) -> None:
        """Before cutoff time, tomorrow is available."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(15, 0)  # 15:00
            cutoff = time(18, 0)  # 18:00

            dates = get_available_dates(cutoff_time=cutoff)

            self.assertEqual(dates[0], date(2026, 2, 11))  # Tomorrow

    def test_after_cutoff_excludes_tomorrow(self) -> None:
        """After cutoff time, tomorrow is not available."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(19, 0)  # 19:00
            cutoff = time(18, 0)  # 18:00

            dates = get_available_dates(cutoff_time=cutoff)

            self.assertEqual(dates[0], date(2026, 2, 12))  # Day after tomorrow

    def test_at_cutoff_excludes_tomorrow(self) -> None:
        """Exactly at cutoff time, tomorrow is not available (too late)."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(18, 0)  # Exactly 18:00
            cutoff = time(18, 0)  # 18:00

            dates = get_available_dates(cutoff_time=cutoff)

            self.assertEqual(dates[0], date(2026, 2, 12))  # Day after tomorrow

    def test_days_ahead_parameter(self) -> None:
        """days_ahead parameter controls number of dates returned."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(15, 0)

            dates = get_available_dates(cutoff_time=None, days_ahead=3)

            self.assertEqual(len(dates), 3)

    def test_returns_chronological_order(self) -> None:
        """Dates are returned in chronological order."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(15, 0)

            dates = get_available_dates(cutoff_time=None, days_ahead=5)

            for i in range(len(dates) - 1):
                self.assertLess(dates[i], dates[i + 1])

    def test_one_minute_before_cutoff_includes_tomorrow(self) -> None:
        """One minute before cutoff, tomorrow is still available."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(17, 59)  # 17:59
            cutoff = time(18, 0)  # 18:00

            dates = get_available_dates(cutoff_time=cutoff)

            self.assertEqual(dates[0], date(2026, 2, 11))  # Tomorrow

    def test_one_minute_after_cutoff_excludes_tomorrow(self) -> None:
        """One minute after cutoff, tomorrow is not available."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(18, 1)  # 18:01
            cutoff = time(18, 0)  # 18:00

            dates = get_available_dates(cutoff_time=cutoff)

            self.assertEqual(dates[0], date(2026, 2, 12))  # Day after tomorrow


class OpenDaysFilterTests(TestCase):
    """Tests for open_days filtering in get_available_dates."""

    def _mock_localtime(self, hour: int, minute: int = 0) -> datetime:
        """Create a mock datetime for testing."""
        return datetime(2026, 2, 10, hour, minute, tzinfo=timezone.get_current_timezone())

    def test_open_days_none_returns_all_days(self) -> None:
        """open_days=None returns 90 dates (same as without param)."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(15, 0)

            dates = get_available_dates(cutoff_time=None, open_days=None)

            self.assertEqual(len(dates), 90)
            self.assertEqual(dates[0], date(2026, 2, 11))  # Tomorrow

    def test_open_days_empty_list_returns_all_days(self) -> None:
        """open_days=[] returns 90 dates (same as without param)."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(15, 0)

            dates = get_available_dates(cutoff_time=None, open_days=[])

            self.assertEqual(len(dates), 90)
            self.assertEqual(dates[0], date(2026, 2, 11))  # Tomorrow

    def test_open_days_filters_weekdays(self) -> None:
        """open_days=[6] (Saturday) returns only Saturdays."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            # 2026-02-10 is a Tuesday
            mock_now.return_value = self._mock_localtime(15, 0)

            dates = get_available_dates(cutoff_time=None, open_days=[6])  # Saturday only

            self.assertGreater(len(dates), 0)
            self.assertTrue(all(d.isoweekday() == 6 for d in dates))

    def test_open_days_days_ahead_means_result_count(self) -> None:
        """days_ahead=3, open_days=[6] returns exactly 3 Saturdays."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(15, 0)

            dates = get_available_dates(cutoff_time=None, days_ahead=3, open_days=[6])

            self.assertEqual(len(dates), 3)
            self.assertTrue(all(d.isoweekday() == 6 for d in dates))

    def test_open_days_with_cutoff_combined(self) -> None:
        """Cutoff 18:00, now is 19:00, open_days=[6]. First result must be Saturday after day-after-tomorrow."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            # 2026-02-10 is a Tuesday, 19:00 (after cutoff)
            # Tomorrow (Feb 11) is excluded by cutoff, so start = Feb 12 (Thursday)
            # First Saturday after Feb 12 is Feb 14
            mock_now.return_value = self._mock_localtime(19, 0)
            cutoff = time(18, 0)

            dates = get_available_dates(cutoff_time=cutoff, open_days=[6])

            self.assertGreater(len(dates), 0)
            # First result should be a Saturday
            self.assertEqual(dates[0].isoweekday(), 6)
            # And it should be after the day-after-tomorrow (Feb 12)
            self.assertGreater(dates[0], date(2026, 2, 12))


class OrderCutoffDaysTests(TestCase):
    """Tests for order_cutoff_days parameter in get_available_dates.

    All scenarios use 2026-02-11 (Wednesday) as 'today'.
    """

    def _mock_wednesday(self, hour: int, minute: int = 0) -> datetime:
        """Create a mock datetime on Wednesday 2026-02-11."""
        return datetime(2026, 2, 11, hour, minute, tzinfo=timezone.get_current_timezone())

    def test_cutoff_days_0_before_cutoff_returns_today(self) -> None:
        """order_cutoff_days=0, cutoff 18:00, 16:00 → today (Wednesday)."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_wednesday(16, 0)

            dates = get_available_dates(cutoff_time=time(18, 0), order_cutoff_days=0, days_ahead=3)

            self.assertEqual(dates[0], date(2026, 2, 11))  # Wednesday (today)

    def test_cutoff_days_0_after_cutoff_returns_tomorrow(self) -> None:
        """order_cutoff_days=0, cutoff 18:00, 19:00 → tomorrow (Thursday)."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_wednesday(19, 0)

            dates = get_available_dates(cutoff_time=time(18, 0), order_cutoff_days=0, days_ahead=3)

            self.assertEqual(dates[0], date(2026, 2, 12))  # Thursday

    def test_cutoff_days_0_no_cutoff_returns_today(self) -> None:
        """order_cutoff_days=0, no cutoff_time, 19:00 → today (Wednesday)."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_wednesday(19, 0)

            dates = get_available_dates(cutoff_time=None, order_cutoff_days=0, days_ahead=3)

            self.assertEqual(dates[0], date(2026, 2, 11))  # Wednesday (today)

    def test_cutoff_days_1_before_cutoff_returns_tomorrow(self) -> None:
        """order_cutoff_days=1, cutoff 18:00, 16:00 → Thursday."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_wednesday(16, 0)

            dates = get_available_dates(cutoff_time=time(18, 0), order_cutoff_days=1, days_ahead=3)

            self.assertEqual(dates[0], date(2026, 2, 12))  # Thursday

    def test_cutoff_days_1_after_cutoff_returns_day_after_tomorrow(self) -> None:
        """order_cutoff_days=1, cutoff 18:00, 19:00 → Friday."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_wednesday(19, 0)

            dates = get_available_dates(cutoff_time=time(18, 0), order_cutoff_days=1, days_ahead=3)

            self.assertEqual(dates[0], date(2026, 2, 13))  # Friday

    def test_cutoff_days_2_before_cutoff_returns_friday(self) -> None:
        """order_cutoff_days=2, cutoff 18:00, 16:00 → Friday."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_wednesday(16, 0)

            dates = get_available_dates(cutoff_time=time(18, 0), order_cutoff_days=2, days_ahead=3)

            self.assertEqual(dates[0], date(2026, 2, 13))  # Friday

    def test_cutoff_days_2_after_cutoff_returns_saturday(self) -> None:
        """order_cutoff_days=2, cutoff 18:00, 19:00 → Saturday."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_wednesday(19, 0)

            dates = get_available_dates(cutoff_time=time(18, 0), order_cutoff_days=2, days_ahead=3)

            self.assertEqual(dates[0], date(2026, 2, 14))  # Saturday

    def test_cutoff_days_2_no_cutoff_returns_friday(self) -> None:
        """order_cutoff_days=2, no cutoff_time, 19:00 → Friday."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_wednesday(19, 0)

            dates = get_available_dates(cutoff_time=None, order_cutoff_days=2, days_ahead=3)

            self.assertEqual(dates[0], date(2026, 2, 13))  # Friday


class BlockedDatesFilterTests(TestCase):
    """Tests for blocked_dates filtering in get_available_dates (sluitingen)."""

    def _mock_localtime(self, year: int, month: int, day: int, hour: int) -> datetime:
        """Create a mock datetime for testing."""
        return datetime(year, month, day, hour, 0, tzinfo=timezone.get_current_timezone())

    def test_blocked_dates_are_excluded(self) -> None:
        """Datums in blocked_dates [25-28 July] vallen weg."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(2026, 7, 20, 10)
            blocked = {date(2026, 7, d) for d in range(25, 29)}

            dates = get_available_dates(cutoff_time=None, days_ahead=14, blocked_dates=blocked)

            self.assertTrue(len(dates) > 0)
            self.assertEqual(set(dates) & blocked, set())

    def test_all_candidates_blocked_returns_empty(self) -> None:
        """Als alle kandidaat-datums geblokkeerd zijn, lege lijst."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(2026, 2, 11, 10)
            blocked = {date(2026, 2, 12) + timedelta(days=i) for i in range(10)}

            dates = get_available_dates(cutoff_time=None, days_ahead=3, blocked_dates=blocked)

            self.assertEqual(dates, [])

    def test_blocked_none_no_filtering(self) -> None:
        """blocked_dates=None filtert niets."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(2026, 7, 20, 10)

            dates = get_available_dates(cutoff_time=None, days_ahead=14, blocked_dates=None)

            self.assertEqual(len(dates), 14)

    def test_non_contiguous_blocked_dates(self) -> None:
        """Meerdere niet-aaneengesloten gesloten dagen vallen allemaal weg; tussenliggende blijft."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(2026, 7, 20, 10)
            blocked = {date(2026, 7, 22), date(2026, 7, 25), date(2026, 7, 30)}

            dates = get_available_dates(cutoff_time=None, days_ahead=14, blocked_dates=blocked)

            self.assertEqual(set(dates) & blocked, set())
            self.assertIn(date(2026, 7, 23), dates)

    def test_blocked_in_past_no_effect(self) -> None:
        """Geblokkeerde datums in het verleden raken de toekomstige kandidaten niet."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            mock_now.return_value = self._mock_localtime(2026, 8, 1, 10)
            blocked = {date(2026, 7, d) for d in range(1, 16)}

            dates = get_available_dates(cutoff_time=None, days_ahead=14, blocked_dates=blocked)

            self.assertEqual(len(dates), 14)


class IsPickupDateClosureTests(MadeFlowTestCase):
    """Fail-closed: is_pickup_date_available weigert een gesloten dag (echte sluiting)."""

    def setUp(self) -> None:
        super().setUp()
        self.loc_a = PickupLocation.objects.create(tenant=self.tenant, name="Winkel A")
        self.loc_b = PickupLocation.objects.create(tenant=self.tenant, name="Markt B")
        # Datums ver genoeg vooruit om cutoff-randen te vermijden.
        self.closed_day = timezone.localdate() + timedelta(days=10)
        self.open_day = timezone.localdate() + timedelta(days=11)

    def test_tenant_wide_closure_blocks_date(self) -> None:
        Announcement.objects.create(
            tenant=self.tenant,
            title="Dicht",
            body="Wij zijn gesloten.",
            start_date=self.closed_day,
            end_date=self.closed_day,
            blocks_orders=True,
        )

        self.assertFalse(
            is_pickup_date_available(
                self.closed_day, self.loc_a, self.tenant, cutoff_time=None, order_cutoff_days=0
            )
        )
        self.assertTrue(
            is_pickup_date_available(
                self.open_day, self.loc_a, self.tenant, cutoff_time=None, order_cutoff_days=0
            )
        )

    def test_location_specific_closure_only_blocks_that_location(self) -> None:
        closure = Announcement.objects.create(
            tenant=self.tenant,
            title="A dicht",
            body="Winkel A gesloten.",
            start_date=self.closed_day,
            end_date=self.closed_day,
            blocks_orders=True,
        )
        closure.pickup_locations.add(self.loc_a)

        self.assertFalse(
            is_pickup_date_available(
                self.closed_day, self.loc_a, self.tenant, cutoff_time=None, order_cutoff_days=0
            )
        )
        self.assertTrue(
            is_pickup_date_available(
                self.closed_day, self.loc_b, self.tenant, cutoff_time=None, order_cutoff_days=0
            )
        )
