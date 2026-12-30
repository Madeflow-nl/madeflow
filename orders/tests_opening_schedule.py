"""Tests for opening_schedule field on PickupLocation."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Tenant
from orders.models import PickupLocation, validate_opening_schedule


def _full_schedule(**overrides: dict[str, Any]) -> dict[str, Any]:
    """Build a valid 7-day schedule with optional per-day overrides.

    Usage:
        _full_schedule()  # all days open 09:00-17:00
        _full_schedule(**{"6": {"open": False, "from": "", "until": ""}})
    """
    base = {str(d): {"open": True, "from": "09:00", "until": "17:00"} for d in range(1, 8)}
    base.update(overrides)
    return base


class ValidateOpeningScheduleTests(TestCase):
    """Tests for the validate_opening_schedule validator."""

    def test_valid_full_schedule(self) -> None:
        """A complete 7-day schedule passes validation."""
        schedule = _full_schedule()
        validate_opening_schedule(schedule)  # should not raise

    def test_empty_dict_is_valid(self) -> None:
        """An empty dict means 'no schedule configured' and is valid."""
        validate_opening_schedule({})  # should not raise

    def test_not_a_dict_raises(self) -> None:
        with self.assertRaises(ValidationError):
            validate_opening_schedule([1, 2, 3])  # type: ignore[arg-type]

    def test_missing_keys_raises(self) -> None:
        """Schedule with only some keys (not all 7) is invalid."""
        schedule = {
            "1": {"open": True, "from": "09:00", "until": "17:00"},
        }
        with self.assertRaises(ValidationError):
            validate_opening_schedule(schedule)

    def test_extra_keys_raises(self) -> None:
        """Schedule with keys outside 1-7 is invalid."""
        schedule = _full_schedule()
        schedule["8"] = {"open": False, "from": "", "until": ""}
        with self.assertRaises(ValidationError):
            validate_opening_schedule(schedule)

    def test_day_value_not_dict_raises(self) -> None:
        schedule = _full_schedule()
        schedule["3"] = "invalid"
        with self.assertRaises(ValidationError):
            validate_opening_schedule(schedule)

    def test_missing_required_keys_in_day_raises(self) -> None:
        schedule = _full_schedule()
        schedule["2"] = {"open": True, "from": "09:00"}  # missing 'until'
        with self.assertRaises(ValidationError):
            validate_opening_schedule(schedule)

    def test_open_not_boolean_raises(self) -> None:
        schedule = _full_schedule()
        schedule["1"]["open"] = "yes"
        with self.assertRaises(ValidationError):
            validate_opening_schedule(schedule)

    def test_invalid_time_format_raises(self) -> None:
        schedule = _full_schedule()
        schedule["1"]["from"] = "9:00"  # missing leading zero
        with self.assertRaises(ValidationError):
            validate_opening_schedule(schedule)

    def test_from_after_until_raises(self) -> None:
        schedule = _full_schedule()
        schedule["1"]["from"] = "18:00"
        schedule["1"]["until"] = "09:00"
        with self.assertRaises(ValidationError):
            validate_opening_schedule(schedule)

    def test_from_equals_until_raises(self) -> None:
        schedule = _full_schedule()
        schedule["1"]["from"] = "09:00"
        schedule["1"]["until"] = "09:00"
        with self.assertRaises(ValidationError):
            validate_opening_schedule(schedule)

    def test_closed_day_allows_empty_times(self) -> None:
        """A closed day (open=False) with empty time strings is valid."""
        schedule = _full_schedule(**{"7": {"open": False, "from": "", "until": ""}})
        validate_opening_schedule(schedule)  # should not raise


class OpeningScheduleSaveSyncTests(TestCase):
    """Tests for save() syncing open_days from opening_schedule."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_save_syncs_open_days_from_schedule(self) -> None:
        """save() sets open_days to match days marked open in schedule."""
        schedule = _full_schedule(
            **{
                "6": {"open": False, "from": "", "until": ""},
                "7": {"open": False, "from": "", "until": ""},
            }
        )
        loc = PickupLocation.objects.create(
            name="Sync Test",
            type="shop",
            opening_schedule=schedule,
            tenant=self.tenant,
        )
        self.assertEqual(sorted(loc.open_days), [1, 2, 3, 4, 5])

    def test_save_all_open_syncs_all_days(self) -> None:
        schedule = _full_schedule()
        loc = PickupLocation.objects.create(
            name="All Open",
            type="shop",
            opening_schedule=schedule,
            tenant=self.tenant,
        )
        self.assertEqual(sorted(loc.open_days), [1, 2, 3, 4, 5, 6, 7])

    def test_save_all_closed_syncs_empty(self) -> None:
        schedule = {str(d): {"open": False, "from": "", "until": ""} for d in range(1, 8)}
        loc = PickupLocation.objects.create(
            name="All Closed",
            type="shop",
            opening_schedule=schedule,
            tenant=self.tenant,
        )
        self.assertEqual(loc.open_days, [])

    def test_save_empty_schedule_preserves_open_days(self) -> None:
        """When opening_schedule is empty, save() does not overwrite open_days."""
        loc = PickupLocation.objects.create(
            name="Legacy",
            type="shop",
            open_days=[6],
            opening_schedule={},
            tenant=self.tenant,
        )
        self.assertEqual(loc.open_days, [6])

    def test_update_schedule_resyncs_open_days(self) -> None:
        """Updating opening_schedule and saving re-syncs open_days."""
        schedule = _full_schedule()
        loc = PickupLocation.objects.create(
            name="Resync",
            type="shop",
            opening_schedule=schedule,
            tenant=self.tenant,
        )
        self.assertEqual(sorted(loc.open_days), [1, 2, 3, 4, 5, 6, 7])

        # Close Saturday and Sunday
        loc.opening_schedule["6"]["open"] = False
        loc.opening_schedule["7"]["open"] = False
        loc.save()
        loc.refresh_from_db()
        self.assertEqual(sorted(loc.open_days), [1, 2, 3, 4, 5])


class FormattedOpeningHoursTests(TestCase):
    """Tests for the formatted_opening_hours property."""

    def test_grouped_consecutive_same_times(self) -> None:
        """Consecutive days with same times are grouped: Ma-Vr 08:00-17:00"""
        schedule = {}
        for d in range(1, 6):
            schedule[str(d)] = {"open": True, "from": "08:00", "until": "17:00"}
        schedule["6"] = {"open": True, "from": "09:00", "until": "16:00"}
        schedule["7"] = {"open": False, "from": "", "until": ""}

        loc = PickupLocation(name="Test", opening_schedule=schedule)
        self.assertEqual(loc.formatted_opening_hours, "Ma-Vr 08:00-17:00, Za 09:00-16:00")

    def test_single_day(self) -> None:
        """A single open day shows without range."""
        schedule = {str(d): {"open": False, "from": "", "until": ""} for d in range(1, 8)}
        schedule["6"] = {"open": True, "from": "09:00", "until": "16:00"}

        loc = PickupLocation(name="Test", opening_schedule=schedule)
        self.assertEqual(loc.formatted_opening_hours, "Za 09:00-16:00")

    def test_fallback_to_opening_hours_when_empty(self) -> None:
        """Empty schedule falls back to the free-text opening_hours field."""
        loc = PickupLocation(
            name="Test",
            opening_hours="Ma-Za 8-17",
            opening_schedule={},
        )
        self.assertEqual(loc.formatted_opening_hours, "Ma-Za 8-17")

    def test_all_closed_returns_empty_string(self) -> None:
        """When all days are closed, returns empty string."""
        schedule = {str(d): {"open": False, "from": "", "until": ""} for d in range(1, 8)}
        loc = PickupLocation(name="Test", opening_schedule=schedule)
        self.assertEqual(loc.formatted_opening_hours, "")

    def test_non_consecutive_days_not_grouped(self) -> None:
        """Non-consecutive days with same times are separate groups."""
        schedule = {str(d): {"open": False, "from": "", "until": ""} for d in range(1, 8)}
        schedule["1"] = {"open": True, "from": "09:00", "until": "17:00"}
        schedule["3"] = {"open": True, "from": "09:00", "until": "17:00"}
        schedule["5"] = {"open": True, "from": "09:00", "until": "17:00"}

        loc = PickupLocation(name="Test", opening_schedule=schedule)
        self.assertEqual(
            loc.formatted_opening_hours, "Ma 09:00-17:00, Wo 09:00-17:00, Vr 09:00-17:00"
        )

    def test_different_times_not_grouped(self) -> None:
        """Consecutive days with different times are separate groups."""
        schedule = {str(d): {"open": False, "from": "", "until": ""} for d in range(1, 8)}
        schedule["1"] = {"open": True, "from": "08:00", "until": "17:00"}
        schedule["2"] = {"open": True, "from": "09:00", "until": "18:00"}

        loc = PickupLocation(name="Test", opening_schedule=schedule)
        self.assertEqual(loc.formatted_opening_hours, "Ma 08:00-17:00, Di 09:00-18:00")
