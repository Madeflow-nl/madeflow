from __future__ import annotations

from datetime import date, timedelta

from django.core.exceptions import ValidationError

from announcements.models import Announcement
from core.test_base import MadeFlowTestCase


class AnnouncementIsCurrentlyActiveTests(MadeFlowTestCase):
    def _make(self, **overrides: object) -> Announcement:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "title": "Test",
            "body": "Body",
            "start_date": date(2026, 5, 10),
            "end_date": date(2026, 5, 20),
            "is_active": True,
            "show_on_website": True,
        }
        defaults.update(overrides)
        return Announcement.objects.create(**defaults)

    def test_is_currently_active_within_period_active_returns_true(self) -> None:
        announcement = self._make()

        self.assertTrue(announcement.is_currently_active(on_date=date(2026, 5, 15)))

    def test_is_currently_active_within_period_inactive_returns_false(self) -> None:
        announcement = self._make(is_active=False)

        self.assertFalse(announcement.is_currently_active(on_date=date(2026, 5, 15)))

    def test_is_currently_active_before_period_returns_false(self) -> None:
        announcement = self._make()

        self.assertFalse(announcement.is_currently_active(on_date=date(2026, 5, 9)))

    def test_is_currently_active_after_period_returns_false(self) -> None:
        announcement = self._make()

        self.assertFalse(announcement.is_currently_active(on_date=date(2026, 5, 21)))

    def test_is_currently_active_end_date_inclusive_returns_true(self) -> None:
        announcement = self._make()

        self.assertTrue(announcement.is_currently_active(on_date=date(2026, 5, 20)))


class AnnouncementCleanTests(MadeFlowTestCase):
    def _build(self, **overrides: object) -> Announcement:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "title": "Test",
            "body": "Body",
            "start_date": date(2026, 5, 10),
            "end_date": date(2026, 5, 20),
            "is_active": True,
            "show_on_website": True,
        }
        defaults.update(overrides)
        return Announcement(**defaults)

    def test_clean_end_before_start_raises(self) -> None:
        announcement = self._build(
            start_date=date(2026, 5, 20),
            end_date=date(2026, 5, 10),
        )

        with self.assertRaises(ValidationError) as ctx:
            announcement.clean()

        self.assertIn("end_date", ctx.exception.message_dict)

    def test_clean_no_channel_selected_raises(self) -> None:
        announcement = self._build(show_on_website=False)

        with self.assertRaises(ValidationError):
            announcement.clean()

    def test_clean_strips_whitespace_on_title_and_body(self) -> None:
        announcement = self._build(title="  Test  ", body="  Body  \n")

        announcement.clean()

        self.assertEqual(announcement.title, "Test")
        self.assertEqual(announcement.body, "Body")


class AnnouncementBlocksOrdersTests(MadeFlowTestCase):
    def _build(self, **overrides: object) -> Announcement:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "title": "Test",
            "body": "Body",
            "start_date": date(2026, 5, 10),
            "end_date": date(2026, 5, 20),
            "is_active": True,
        }
        defaults.update(overrides)
        return Announcement(**defaults)

    def test_blocks_orders_defaults_to_false(self) -> None:
        announcement = Announcement.objects.create(
            tenant=self.tenant,
            title="Test",
            body="Body",
            start_date=date(2026, 5, 10),
            end_date=date(2026, 5, 20),
            show_on_website=True,
        )

        self.assertIs(announcement.blocks_orders, False)

    def test_clean_blocking_without_channel_is_allowed(self) -> None:
        announcement = self._build(blocks_orders=True)

        announcement.clean()  # mag geen ValidationError opwerpen

    def test_clean_non_blocking_without_channel_still_raises(self) -> None:
        announcement = self._build(blocks_orders=False)

        with self.assertRaises(ValidationError):
            announcement.clean()

    def test_pickup_locations_can_be_empty(self) -> None:
        announcement = Announcement.objects.create(
            tenant=self.tenant,
            title="Test",
            body="Body",
            start_date=date(2026, 5, 10),
            end_date=date(2026, 5, 20),
            blocks_orders=True,
        )

        self.assertEqual(announcement.pickup_locations.count(), 0)


class AnnouncementStrTests(MadeFlowTestCase):
    def test_str_returns_title_with_period(self) -> None:
        start = date(2026, 5, 10)
        end = start + timedelta(days=10)
        announcement = Announcement.objects.create(
            tenant=self.tenant,
            title="Verbouwing",
            body="We zijn dicht.",
            start_date=start,
            end_date=end,
            show_on_website=True,
        )

        self.assertEqual(str(announcement), f"Verbouwing ({start} t/m {end})")
