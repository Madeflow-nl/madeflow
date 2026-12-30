"""Tests for the locaties settings tab (opening schedule UI)."""

from __future__ import annotations

import json
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from core.models import Tenant, TenantStaff
from orders.models import PickupLocation


class SettingsLocatiesTests(TestCase):
    """Tests for create/update of locations with opening_schedule via settings."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        UserModel = get_user_model()
        self.staff_user = UserModel.objects.create_user(
            username="locatieuser",
            email="locatie@example.com",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(
            user=self.staff_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
        )
        self.client.force_login(self.staff_user)
        self.url = reverse("core:settings_tab", kwargs={"tab": "locaties"})

    def test_create_location_with_opening_schedule(self) -> None:
        """POST create with opening_schedule saves schedule and syncs open_days."""
        schedule = {
            "1": {"open": True, "from": "08:00", "until": "17:00"},
            "2": {"open": True, "from": "08:00", "until": "17:00"},
            "3": {"open": False, "from": "", "until": ""},
            "4": {"open": False, "from": "", "until": ""},
            "5": {"open": True, "from": "08:00", "until": "17:00"},
            "6": {"open": False, "from": "", "until": ""},
            "7": {"open": False, "from": "", "until": ""},
        }
        self.client.post(
            self.url,
            {
                "action": "create",
                "name": "Testlocatie",
                "type": "shop",
                "opening_schedule": json.dumps(schedule),
            },
        )
        location = PickupLocation.objects.get(name="Testlocatie")
        self.assertEqual(location.opening_schedule, schedule)
        self.assertEqual(sorted(location.open_days), [1, 2, 5])

    def test_update_location_opening_schedule(self) -> None:
        """POST update changes opening_schedule and re-syncs open_days."""
        location = PickupLocation.objects.create(
            name="Update Test",
            type="shop",
            tenant=self.tenant,
        )
        schedule = {
            "1": {"open": True, "from": "09:00", "until": "17:00"},
            "2": {"open": False, "from": "", "until": ""},
            "3": {"open": False, "from": "", "until": ""},
            "4": {"open": False, "from": "", "until": ""},
            "5": {"open": False, "from": "", "until": ""},
            "6": {"open": True, "from": "10:00", "until": "15:00"},
            "7": {"open": False, "from": "", "until": ""},
        }
        self.client.post(
            self.url,
            {
                "action": "update",
                "location_id": str(location.id),
                "name": "Update Test",
                "type": "shop",
                "opening_schedule": json.dumps(schedule),
            },
        )
        location.refresh_from_db()
        self.assertEqual(location.opening_schedule, schedule)
        self.assertEqual(sorted(location.open_days), [1, 6])

    def test_create_location_without_schedule(self) -> None:
        """POST create without opening_schedule defaults to empty dict."""
        self.client.post(
            self.url,
            {
                "action": "create",
                "name": "No Schedule",
                "type": "shop",
            },
        )
        location = PickupLocation.objects.get(name="No Schedule")
        self.assertEqual(location.opening_schedule, {})

    def test_create_location_with_invalid_schedule_json(self) -> None:
        """POST create with invalid JSON defaults to empty dict."""
        self.client.post(
            self.url,
            {
                "action": "create",
                "name": "Bad JSON",
                "type": "shop",
                "opening_schedule": "not-json",
            },
        )
        location = PickupLocation.objects.get(name="Bad JSON")
        self.assertEqual(location.opening_schedule, {})

    def test_locaties_tab_renders(self) -> None:
        """GET locaties tab renders successfully."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Afhaallocaties")

    def test_locaties_tab_shows_formatted_hours(self) -> None:
        """Location view shows formatted_opening_hours from schedule."""
        schedule = {
            "1": {"open": True, "from": "08:00", "until": "17:00"},
            "2": {"open": True, "from": "08:00", "until": "17:00"},
            "3": {"open": True, "from": "08:00", "until": "17:00"},
            "4": {"open": True, "from": "08:00", "until": "17:00"},
            "5": {"open": True, "from": "08:00", "until": "17:00"},
            "6": {"open": False, "from": "", "until": ""},
            "7": {"open": False, "from": "", "until": ""},
        }
        PickupLocation.objects.create(
            name="Hours Test",
            type="shop",
            opening_schedule=schedule,
            tenant=self.tenant,
        )
        response = self.client.get(self.url)
        self.assertContains(response, "Ma-Vr 08:00-17:00")

    def test_update_preserves_existing_opening_schedule(self) -> None:
        """Updating a location must not wipe an existing opening_schedule.

        Regression: the edit form used |escapejs which produces Python repr
        (single quotes, True/False) instead of valid JSON, causing the JS
        to fall back to {} and overwrite the real schedule on save.
        """
        schedule = {
            "1": {"open": True, "from": "08:00", "until": "17:00"},
            "2": {"open": True, "from": "08:00", "until": "17:00"},
            "3": {"open": False, "from": "", "until": ""},
            "4": {"open": False, "from": "", "until": ""},
            "5": {"open": True, "from": "08:00", "until": "17:00"},
            "6": {"open": False, "from": "", "until": ""},
            "7": {"open": False, "from": "", "until": ""},
        }
        location = PickupLocation.objects.create(
            name="Preserve Test",
            type="shop",
            tenant=self.tenant,
            opening_schedule=schedule,
        )
        # GET the page and verify the rendered HTML contains valid JSON
        response = self.client.get(self.url)
        content = response.content.decode()
        # The data-schedule-init attribute must contain parseable JSON
        import re

        match = re.search(
            r'data-schedule-init="([^"]*)"',
            content,
        )
        self.assertIsNotNone(match, "data-schedule-init attribute not found")
        from html import unescape

        raw = unescape(match.group(1))  # type: ignore[union-attr]
        parsed = json.loads(raw)  # should not raise
        self.assertTrue(parsed["1"]["open"])
        self.assertEqual(parsed["1"]["from"], "08:00")

        # Now simulate a re-submit with the same schedule (as the JS would)
        self.client.post(
            self.url,
            {
                "action": "update",
                "location_id": str(location.id),
                "name": "Preserve Test",
                "type": "shop",
                "opening_schedule": json.dumps(schedule),
            },
        )
        location.refresh_from_db()
        self.assertEqual(location.opening_schedule, schedule)
        self.assertEqual(sorted(location.open_days), [1, 2, 5])

    def test_create_location_with_image(self) -> None:
        """POST create with image upload saves the image."""
        img = Image.new("RGB", (100, 100), color="red")
        buf = BytesIO()
        img.save(buf, format="JPEG")
        buf.seek(0)
        image_file = SimpleUploadedFile("test.jpg", buf.read(), content_type="image/jpeg")

        self.client.post(
            self.url,
            {
                "action": "create",
                "name": "Met Foto",
                "type": "shop",
                "image": image_file,
            },
        )
        location = PickupLocation.objects.get(name="Met Foto")
        self.assertTrue(location.image)
        self.assertIn("locations/", location.image.name)


class EigenVerkooppuntVinkjeTests(TestCase):
    """Het vinkje "Eigen verkooppunt" bij de locatie, los van afhalen."""

    tenant: Tenant
    url: str

    # Zelfde ingelogde eigenaar als hierboven, zonder diens tests te herhalen.
    setUp = SettingsLocatiesTests.setUp

    def test_aanmaken_met_vinkje(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "create",
                "name": "Markt Teststad",
                "type": "shop",
                "is_active": "on",
                "is_eigen_verkooppunt": "on",
            },
        )
        punt = PickupLocation.objects.get(name="Markt Teststad")
        self.assertTrue(punt.is_eigen_verkooppunt)
        self.assertTrue(punt.is_active)

    def test_aanmaken_zonder_vinkje_is_gewone_locatie(self) -> None:
        self.client.post(self.url, {"action": "create", "name": "Afhaalpunt", "type": "shop"})
        self.assertFalse(PickupLocation.objects.get(name="Afhaalpunt").is_eigen_verkooppunt)

    def test_wijzigen_zet_en_haalt_het_vinkje_weg(self) -> None:
        punt = PickupLocation.objects.create(name="Markt Teststad", type="shop", tenant=self.tenant)
        basis = {
            "action": "update",
            "location_id": str(punt.id),
            "name": "Markt Teststad",
            "type": "shop",
        }

        self.client.post(self.url, {**basis, "is_eigen_verkooppunt": "on"})
        punt.refresh_from_db()
        self.assertTrue(punt.is_eigen_verkooppunt)

        self.client.post(self.url, basis)
        punt.refresh_from_db()
        self.assertFalse(punt.is_eigen_verkooppunt)
