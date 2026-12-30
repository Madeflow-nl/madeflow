from __future__ import annotations

from datetime import date

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from announcements.models import Announcement
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import PickupLocation


def _make_announcement(tenant, **overrides) -> Announcement:  # type: ignore[no-untyped-def]
    defaults: dict[str, object] = {
        "tenant": tenant,
        "title": "Test",
        "body": "Body",
        "start_date": date(2026, 5, 10),
        "end_date": date(2026, 5, 20),
        "is_active": True,
        "show_on_website": True,
    }
    defaults.update(overrides)
    return Announcement.objects.create(**defaults)


def _valid_post_data(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "title": "Verbouwing",
        "body": "We zijn dicht.",
        "start_date": "2026-06-01",
        "end_date": "2026-06-30",
        "is_active": "on",
        "show_on_website": "on",
    }
    data.update(overrides)
    return data


class MededelingenSettingsViewTests(MadeFlowTestCase):
    """Tests voor de settings-tab: lijst + toggle + permissions."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "mededelingen"})

    def test_get_list_owner_renders_empty_state(self) -> None:
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nog geen mededelingen ingepland")

    def test_get_list_owner_renders_existing(self) -> None:
        _make_announcement(self.tenant, title="Eerste mededeling")
        _make_announcement(self.tenant, title="Tweede mededeling")

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Eerste mededeling")
        self.assertContains(response, "Tweede mededeling")

    def test_post_toggle_flips_is_active(self) -> None:
        announcement = _make_announcement(self.tenant, is_active=True)

        response = self.client.post(
            self.url,
            {"action": "toggle", "pk": announcement.pk},
        )

        self.assertEqual(response.status_code, 302)
        announcement.refresh_from_db()
        self.assertFalse(announcement.is_active)

    def test_post_delete_owner_removes_announcement(self) -> None:
        announcement = _make_announcement(self.tenant)

        response = self.client.post(
            self.url,
            {"action": "delete", "pk": announcement.pk},
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Announcement.objects.filter(pk=announcement.pk).exists())

    def test_get_list_staff_returns_403(self) -> None:
        staff_user = User.objects.create_user(username="employee", password="x")
        TenantStaff.objects.create(
            user=staff_user, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )
        staff_client = Client()
        staff_client.login(username="employee", password="x")

        response = staff_client.get(self.url)

        self.assertEqual(response.status_code, 403)

    def test_anonymous_redirected_to_login(self) -> None:
        anon_client = Client()

        response = anon_client.get(self.url)

        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])


class MededelingenCreateViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("announcements:create")

    def test_post_create_owner_saves(self) -> None:
        response = self.client.post(self.url, _valid_post_data(title="Nieuwe melding"))

        self.assertEqual(response.status_code, 302)
        announcement = Announcement.objects.get(title="Nieuwe melding")
        self.assertEqual(announcement.tenant, self.tenant)
        self.assertEqual(announcement.created_by, self.user)

    def test_post_create_with_pickup_locations_persists_m2m(self) -> None:
        loc = PickupLocation.objects.create(tenant=self.tenant, name="Winkel centrum")

        response = self.client.post(
            self.url,
            _valid_post_data(title="Kerst dicht", blocks_orders="on", pickup_locations=[loc.pk]),
        )

        self.assertEqual(response.status_code, 302)
        announcement = Announcement.objects.get(title="Kerst dicht")
        self.assertTrue(announcement.blocks_orders)
        self.assertEqual(list(announcement.pickup_locations.all()), [loc])

    def test_post_create_invalid_renders_form_with_errors(self) -> None:
        response = self.client.post(
            self.url,
            _valid_post_data(start_date="2026-06-30", end_date="2026-06-01"),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Einddatum moet op of na startdatum liggen")
        self.assertFalse(Announcement.objects.exists())


class MededelingenEditViewTests(MadeFlowTestCase):
    def test_post_edit_owner_mutates(self) -> None:
        announcement = _make_announcement(self.tenant, title="Oud")
        url = reverse("announcements:edit", kwargs={"pk": announcement.pk})

        response = self.client.post(url, _valid_post_data(title="Nieuw"))

        self.assertEqual(response.status_code, 302)
        announcement.refresh_from_db()
        self.assertEqual(announcement.title, "Nieuw")


class MededelingenTenantIsolationTests(TwoTenantTestCase):
    def test_post_toggle_other_tenant_pk_does_not_mutate(self) -> None:
        other = _make_announcement(self.other_tenant, is_active=True)
        url = reverse("core:settings_tab", kwargs={"tab": "mededelingen"})

        self.client.post(url, {"action": "toggle", "pk": other.pk})

        other.refresh_from_db()
        self.assertTrue(other.is_active)

    def test_get_edit_other_tenant_pk_returns_404(self) -> None:
        other = _make_announcement(self.other_tenant)
        url = reverse("announcements:edit", kwargs={"pk": other.pk})

        response = self.client.get(url)

        self.assertEqual(response.status_code, 404)

    def test_post_delete_other_tenant_pk_does_not_remove(self) -> None:
        other = _make_announcement(self.other_tenant)
        url = reverse("core:settings_tab", kwargs={"tab": "mededelingen"})

        self.client.post(url, {"action": "delete", "pk": other.pk})

        self.assertTrue(Announcement.objects.filter(pk=other.pk).exists())
