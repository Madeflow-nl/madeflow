"""
Unit tests for pricing utilities.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.test import TestCase

from pricing.date_utils import normalize_pickup_date


class NormalizePickupDateTests(TestCase):
    """Test normalize_pickup_date with various formats."""

    def test_iso_date_string(self) -> None:
        """Test ISO date format: YYYY-MM-DD"""
        result = normalize_pickup_date("2026-02-01")
        self.assertEqual(result, date(2026, 2, 1))

    def test_iso_datetime_string(self) -> None:
        """Test ISO datetime format: YYYY-MM-DDTHH:MM:SS"""
        result = normalize_pickup_date("2026-02-01T00:00:00")
        self.assertEqual(result, date(2026, 2, 1))

    def test_iso_datetime_with_z(self) -> None:
        """Test ISO datetime with Z suffix"""
        result = normalize_pickup_date("2026-02-01T00:00:00Z")
        self.assertEqual(result, date(2026, 2, 1))

    def test_datetime_string_space_separated(self) -> None:
        """Test datetime string with space separator"""
        result = normalize_pickup_date("2026-02-01 00:00:00")
        self.assertEqual(result, date(2026, 2, 1))

    def test_european_date_format_dash(self) -> None:
        """Test European date format: DD-MM-YYYY"""
        result = normalize_pickup_date("01-02-2026")
        self.assertEqual(result, date(2026, 2, 1))

    def test_european_date_format_slash(self) -> None:
        """Test European date format: DD/MM/YYYY"""
        result = normalize_pickup_date("01/02/2026")
        self.assertEqual(result, date(2026, 2, 1))

    def test_us_date_format_dash(self) -> None:
        """Test US date format: MM-DD-YYYY"""
        result = normalize_pickup_date("02-01-2026")
        self.assertEqual(result, date(2026, 2, 1))

    def test_us_date_format_slash(self) -> None:
        """Test US date format: MM/DD/YYYY"""
        result = normalize_pickup_date("02/01/2026")
        self.assertEqual(result, date(2026, 2, 1))

    def test_timestamp_seconds(self) -> None:
        """Test integer timestamp in seconds"""
        # Calculate correct timestamp for 2026-02-01 00:00:00 UTC
        from datetime import datetime
        from zoneinfo import ZoneInfo

        dt = datetime(2026, 2, 1, 0, 0, 0, tzinfo=ZoneInfo("UTC"))
        timestamp = int(dt.timestamp())
        result = normalize_pickup_date(timestamp)
        self.assertEqual(result, date(2026, 2, 1))

    def test_timestamp_string(self) -> None:
        """Test numeric string timestamp"""
        # Calculate correct timestamp for 2026-02-01 00:00:00 UTC
        from datetime import datetime
        from zoneinfo import ZoneInfo

        dt = datetime(2026, 2, 1, 0, 0, 0, tzinfo=ZoneInfo("UTC"))
        timestamp_str = str(int(dt.timestamp()))
        result = normalize_pickup_date(timestamp_str)
        self.assertEqual(result, date(2026, 2, 1))

    def test_date_object(self) -> None:
        """Test date object input"""
        input_date = date(2026, 2, 1)
        result = normalize_pickup_date(input_date)
        self.assertEqual(result, input_date)

    def test_datetime_object(self) -> None:
        """Test datetime object input"""
        input_datetime = datetime(2026, 2, 1, 12, 0, 0, tzinfo=ZoneInfo("UTC"))
        result = normalize_pickup_date(input_datetime)
        self.assertEqual(result, date(2026, 2, 1))

    def test_none_value(self) -> None:
        """Test None input"""
        result = normalize_pickup_date(None)
        self.assertIsNone(result)

    def test_empty_string(self) -> None:
        """Test empty string input"""
        result = normalize_pickup_date("")
        self.assertIsNone(result)

    def test_invalid_format(self) -> None:
        """Test invalid date format"""
        result = normalize_pickup_date("not-a-date")
        self.assertIsNone(result)

    def test_iso_with_timezone(self) -> None:
        """Test ISO datetime with timezone offset"""
        result = normalize_pickup_date("2026-02-01T00:00:00+00:00")
        self.assertEqual(result, date(2026, 2, 1))
