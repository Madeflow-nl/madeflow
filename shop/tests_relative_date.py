"""Tests voor relatief-datum helper en template-tag."""

from __future__ import annotations

from datetime import date

from django.test import SimpleTestCase

from shop.templatetags.relative_date import relative_label_text


class RelativeLabelTextTests(SimpleTestCase):
    """Pure-function tests voor relative_label_text.

    Gebruikt een deterministische ``today`` parameter om flakiness bij
    datum-rollover te voorkomen.
    """

    today = date(2026, 5, 18)

    def test_none_input_returns_empty(self) -> None:
        self.assertEqual(relative_label_text(None, self.today), "")

    def test_same_day_returns_vandaag(self) -> None:
        self.assertEqual(relative_label_text(self.today, self.today), "vandaag")

    def test_next_day_returns_morgen(self) -> None:
        self.assertEqual(relative_label_text(date(2026, 5, 19), self.today), "morgen")

    def test_two_days_returns_over_2_dagen(self) -> None:
        self.assertEqual(relative_label_text(date(2026, 5, 20), self.today), "over 2 dagen")

    def test_seven_days_returns_over_7_dagen(self) -> None:
        self.assertEqual(relative_label_text(date(2026, 5, 25), self.today), "over 7 dagen")

    def test_eight_days_returns_empty(self) -> None:
        """Verder dan 7 dagen vooruit: geen pill, absolute datum is duidelijker."""
        self.assertEqual(relative_label_text(date(2026, 5, 26), self.today), "")

    def test_past_returns_empty(self) -> None:
        """Verleden krijgt geen relatief-pill (zit alleen op actieve cards)."""
        self.assertEqual(relative_label_text(date(2026, 5, 17), self.today), "")
