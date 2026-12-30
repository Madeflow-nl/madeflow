from __future__ import annotations

from datetime import date

from announcements.forms import (
    AnnouncementForm,
    DeleteAnnouncementForm,
    ToggleAnnouncementForm,
)
from announcements.models import Announcement
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import PickupLocation


def _valid_form_data(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "title": "Test",
        "body": "Body",
        "start_date": "2026-05-15",
        "end_date": "2026-05-20",
        "is_active": "on",
        "show_on_website": "on",
    }
    data.update(overrides)
    return data


class AnnouncementFormTests(MadeFlowTestCase):
    def test_valid_data_is_valid_and_cleaned(self) -> None:
        form = AnnouncementForm(_valid_form_data(), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["title"], "Test")
        self.assertEqual(form.cleaned_data["body"], "Body")
        self.assertIs(form.cleaned_data["show_on_website"], True)

    def test_end_before_start_invalid(self) -> None:
        form = AnnouncementForm(
            _valid_form_data(start_date="2026-05-20", end_date="2026-05-15"),
            tenant=self.tenant,
        )

        self.assertFalse(form.is_valid())
        self.assertIn("end_date", form.errors)

    def test_no_channel_invalid(self) -> None:
        data = _valid_form_data()
        data.pop("show_on_website")
        form = AnnouncementForm(data, tenant=self.tenant)

        self.assertFalse(form.is_valid())

    def test_empty_title_invalid(self) -> None:
        form = AnnouncementForm(_valid_form_data(title=""), tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("title", form.errors)

    def test_empty_body_invalid(self) -> None:
        form = AnnouncementForm(_valid_form_data(body=""), tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("body", form.errors)

    def test_whitespace_in_title_stripped(self) -> None:
        form = AnnouncementForm(_valid_form_data(title="  Hallo  "), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["title"], "Hallo")


class AnnouncementFormBlocksOrdersTests(MadeFlowTestCase):
    def test_blocking_without_channel_is_valid(self) -> None:
        data = _valid_form_data(blocks_orders="on")
        data.pop("show_on_website")
        form = AnnouncementForm(data, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIs(form.cleaned_data["blocks_orders"], True)

    def test_non_blocking_without_channel_still_invalid(self) -> None:
        data = _valid_form_data()
        data.pop("show_on_website")
        form = AnnouncementForm(data, tenant=self.tenant)

        self.assertFalse(form.is_valid())

    def test_pickup_locations_coerced_to_instances(self) -> None:
        loc = PickupLocation.objects.create(tenant=self.tenant, name="Winkel centrum")
        data = _valid_form_data(blocks_orders="on", pickup_locations=[loc.pk])
        form = AnnouncementForm(data, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIn(loc, form.cleaned_data["pickup_locations"])


class AnnouncementFormTenantIsolationTests(TwoTenantTestCase):
    def test_other_tenant_location_rejected(self) -> None:
        other_loc = PickupLocation.objects.create(tenant=self.other_tenant, name="Andere winkel")
        data = _valid_form_data(blocks_orders="on", pickup_locations=[other_loc.pk])
        form = AnnouncementForm(data, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("pickup_locations", form.errors)


class ToggleAnnouncementFormTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.announcement = Announcement.objects.create(
            tenant=self.tenant,
            title="A",
            body="Body",
            start_date=date(2026, 5, 10),
            end_date=date(2026, 5, 20),
            show_on_website=True,
        )
        self.other_announcement = Announcement.objects.create(
            tenant=self.other_tenant,
            title="B",
            body="Body",
            start_date=date(2026, 5, 10),
            end_date=date(2026, 5, 20),
            show_on_website=True,
        )

    def test_toggle_form_valid_pk(self) -> None:
        form = ToggleAnnouncementForm(
            {"pk": self.announcement.pk},
            tenant=self.tenant,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["pk"], self.announcement)

    def test_toggle_form_other_tenant_pk_invalid(self) -> None:
        form = ToggleAnnouncementForm(
            {"pk": self.other_announcement.pk},
            tenant=self.tenant,
        )

        self.assertFalse(form.is_valid())


class DeleteAnnouncementFormTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.announcement = Announcement.objects.create(
            tenant=self.tenant,
            title="A",
            body="Body",
            start_date=date(2026, 5, 10),
            end_date=date(2026, 5, 20),
            show_on_website=True,
        )
        self.other_announcement = Announcement.objects.create(
            tenant=self.other_tenant,
            title="B",
            body="Body",
            start_date=date(2026, 5, 10),
            end_date=date(2026, 5, 20),
            show_on_website=True,
        )

    def test_delete_form_valid_pk(self) -> None:
        form = DeleteAnnouncementForm(
            {"pk": self.announcement.pk},
            tenant=self.tenant,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["pk"], self.announcement)

    def test_delete_form_other_tenant_pk_invalid(self) -> None:
        form = DeleteAnnouncementForm(
            {"pk": self.other_announcement.pk},
            tenant=self.tenant,
        )

        self.assertFalse(form.is_valid())
