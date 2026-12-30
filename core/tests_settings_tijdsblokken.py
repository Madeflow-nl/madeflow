"""Tests voor de instellingen-tab Tijdsblokken voor afhaal (COMMIT_4a + 4b)."""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.forms_tijdsblokken import (
    CopyDayForm,
    GenerateSlotsForm,
    PickupLocationTimeSlotsForm,
    PickupSlotForm,
    TenantTimeSlotsSettingsForm,
)
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, PickupLocation, PickupSlot


class TenantTimeSlotsSettingsFormTests(MadeFlowTestCase):
    """Form-laag: valid + invalid per ADR-0002 R3."""

    def test_valid_data(self) -> None:
        form = TenantTimeSlotsSettingsForm(
            {"time_slots_enabled": True, "default_slot_capacity": 5},
            instance=self.tenant,
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["default_slot_capacity"], 5)

    def test_negative_capacity_invalid(self) -> None:
        form = TenantTimeSlotsSettingsForm(
            {"default_slot_capacity": -1},
            instance=self.tenant,
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())

    def test_non_numeric_capacity_invalid(self) -> None:
        form = TenantTimeSlotsSettingsForm(
            {"default_slot_capacity": "abc"},
            instance=self.tenant,
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())

    def test_zero_capacity_invalid(self) -> None:
        # Capaciteit 0 = blok kan nooit geboekt worden; dat regel je met de toggle,
        # niet met capaciteit 0. Model heeft MinValueValidator(1) (COMMIT_1).
        form = TenantTimeSlotsSettingsForm(
            {"default_slot_capacity": 0},
            instance=self.tenant,
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())


class TijdsblokkenSettingsViewTests(MadeFlowTestCase):
    """View-integratie: GET, POST happy/invalid, auth."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "tijdsblokken"})

    def test_get_renders_tab(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tijdsblokken-functie")

    def test_save_tenant_toggle_updates_toggle_only(self) -> None:
        # Het schuifje slaat zichzelf op (auto-opslaan) zonder het capaciteit-getal te
        # wissen, ook al zit dat veld niet in het toggle-mini-form.
        self.tenant.time_slots_enabled = False
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        response = self.client.post(
            self.url,
            {"action": "save_tenant_toggle", "time_slots_enabled": "on"},
        )
        self.assertEqual(response.status_code, 302)
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.time_slots_enabled)
        self.assertEqual(self.tenant.default_slot_capacity, 5)

    def test_save_tenant_capacity_updates_capacity_only(self) -> None:
        # Het getal heeft zijn eigen knop en mag het schuifje niet omzetten.
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        response = self.client.post(
            self.url,
            {"action": "save_tenant_capacity", "default_slot_capacity": "8"},
        )
        self.assertEqual(response.status_code, 302)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.default_slot_capacity, 8)
        self.assertTrue(self.tenant.time_slots_enabled)

    def test_save_tenant_capacity_invalid_does_not_update(self) -> None:
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["default_slot_capacity"])
        response = self.client.post(
            self.url,
            {"action": "save_tenant_capacity", "default_slot_capacity": "-1"},
        )
        self.assertEqual(response.status_code, 302)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.default_slot_capacity, 5)

    def test_unknown_action_does_not_change_state(self) -> None:
        # De oude lege/"save_tenant"-tokens bestaan niet meer; een ongeldige action
        # mag niets wijzigen (fail-closed dispatch).
        self.tenant.time_slots_enabled = False
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        response = self.client.post(
            self.url,
            {"action": "save_tenant", "time_slots_enabled": "on", "default_slot_capacity": "9"},
        )
        self.assertEqual(response.status_code, 302)
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.time_slots_enabled)
        self.assertEqual(self.tenant.default_slot_capacity, 5)

    def test_saved_hint_shows_once_after_toggle(self) -> None:
        # Het "Opgeslagen"-vinkje hangt aan de redirect (sessie-flag), niet aan de
        # toggle-staat: het verschijnt eenmalig en niet bij elke page-load.
        self.client.post(
            self.url,
            {"action": "save_tenant_toggle", "time_slots_enabled": "on"},
        )
        first = self.client.get(self.url)
        self.assertContains(first, "Opgeslagen")
        second = self.client.get(self.url)
        self.assertNotContains(second, "Opgeslagen")

    def test_non_staff_denied(self) -> None:
        outsider = get_user_model().objects.create_user(
            username="outsider",
            password="outsiderpass",
        )
        client = self.client_class()
        client.login(username="outsider", password="outsiderpass")
        response = client.get(self.url)
        self.assertNotEqual(response.status_code, 200)


class TijdsblokkenSettingsIsolationTests(TwoTenantTestCase):
    """Tenant A's POST raakt tenant B's velden niet."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "tijdsblokken"})
        self.other_tenant.time_slots_enabled = False
        self.other_tenant.default_slot_capacity = 5
        self.other_tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])

    def test_post_does_not_touch_other_tenant(self) -> None:
        self.client.post(
            self.url,
            {"action": "save_tenant_toggle", "time_slots_enabled": "on"},
        )
        self.client.post(
            self.url,
            {"action": "save_tenant_capacity", "default_slot_capacity": "9"},
        )
        self.other_tenant.refresh_from_db()
        self.assertFalse(self.other_tenant.time_slots_enabled)
        self.assertEqual(self.other_tenant.default_slot_capacity, 5)


# === COMMIT_4b: per-locatie ===


class PickupLocationTimeSlotsFormTests(MadeFlowTestCase):
    """Form-laag voor per-locatie instellingen."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel A")

    def test_valid_enabled_with_capacity(self) -> None:
        form = PickupLocationTimeSlotsForm(
            {"time_slots_enabled": True, "slot_capacity_override": 8},
            instance=self.location,
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["slot_capacity_override"], 8)

    def test_valid_disabled_without_capacity(self) -> None:
        form = PickupLocationTimeSlotsForm(
            {"time_slots_enabled": False},
            instance=self.location,
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["slot_capacity_override"])

    def test_negative_capacity_invalid(self) -> None:
        form = PickupLocationTimeSlotsForm(
            {"slot_capacity_override": -1},
            instance=self.location,
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())


class PickupSlotFormTests(MadeFlowTestCase):
    """Form-laag voor een enkel tijdsblok (cross-field + overlap)."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel A")

    def test_valid(self) -> None:
        form = PickupSlotForm(
            {"weekday": "1", "start_time": "09:00", "end_time": "10:00"},
            tenant=self.tenant,
            location=self.location,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["weekday"], 1)

    def test_start_after_end_invalid(self) -> None:
        form = PickupSlotForm(
            {"weekday": "1", "start_time": "11:00", "end_time": "10:00"},
            tenant=self.tenant,
            location=self.location,
        )
        self.assertFalse(form.is_valid())

    def test_weekday_out_of_range_invalid(self) -> None:
        form = PickupSlotForm(
            {"weekday": "8", "start_time": "09:00", "end_time": "10:00"},
            tenant=self.tenant,
            location=self.location,
        )
        self.assertFalse(form.is_valid())

    def test_overlap_invalid(self) -> None:
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )
        form = PickupSlotForm(
            {"weekday": "1", "start_time": "09:30", "end_time": "10:30"},
            tenant=self.tenant,
            location=self.location,
        )
        self.assertFalse(form.is_valid())


class GenerateSlotsFormTests(MadeFlowTestCase):
    """Form-laag voor de genereer-knop (COMMIT_3)."""

    def test_valid_coerces_block_minutes(self) -> None:
        form = GenerateSlotsForm({"block_minutes": "60", "overwrite": "1"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["block_minutes"], 60)
        self.assertTrue(form.cleaned_data["overwrite"])

    def test_valid_without_overwrite(self) -> None:
        form = GenerateSlotsForm({"block_minutes": "30"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["block_minutes"], 30)
        self.assertFalse(form.cleaned_data["overwrite"])

    def test_invalid_block_minutes(self) -> None:
        form = GenerateSlotsForm({"block_minutes": "45"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())


_MONDAY_OPEN_SCHEDULE = {
    "1": {"open": True, "from": "08:00", "until": "12:00"},
    "2": {"open": False, "from": "", "until": ""},
    "3": {"open": False, "from": "", "until": ""},
    "4": {"open": False, "from": "", "until": ""},
    "5": {"open": False, "from": "", "until": ""},
    "6": {"open": False, "from": "", "until": ""},
    "7": {"open": False, "from": "", "until": ""},
}


class GenerateSlotsViewTests(MadeFlowTestCase):
    """View-integratie voor het genereren van blokken uit openingstijden."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "tijdsblokken"})
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel A",
            opening_schedule=_MONDAY_OPEN_SCHEDULE,
        )

    def _monday_count(self) -> int:
        return int(
            PickupSlot.objects.for_tenant(self.tenant)
            .filter(location=self.location, weekday=1)
            .count()
        )

    def test_generate_fills_week(self) -> None:
        self.client.post(
            self.url,
            {"action": "generate_slots", "location_id": self.location.id, "block_minutes": "60"},
        )
        self.assertEqual(self._monday_count(), 4)  # 08:00-12:00 @ 60 = 4 blokken

    def test_invalid_block_minutes_creates_nothing(self) -> None:
        response = self.client.post(
            self.url,
            {"action": "generate_slots", "location_id": self.location.id, "block_minutes": "45"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).count(), 0)

    def test_overwrite_replaces_existing(self) -> None:
        self.client.post(
            self.url,
            {"action": "generate_slots", "location_id": self.location.id, "block_minutes": "60"},
        )
        self.client.post(
            self.url,
            {
                "action": "generate_slots",
                "location_id": self.location.id,
                "block_minutes": "30",
                "overwrite": "1",
            },
        )
        self.assertEqual(self._monday_count(), 8)  # 08:00-12:00 @ 30 = 8 blokken

    def test_no_overwrite_does_not_duplicate(self) -> None:
        self.client.post(
            self.url,
            {"action": "generate_slots", "location_id": self.location.id, "block_minutes": "60"},
        )
        self.client.post(
            self.url,
            {"action": "generate_slots", "location_id": self.location.id, "block_minutes": "60"},
        )
        self.assertEqual(self._monday_count(), 4)

    def test_generate_balk_renders_for_enabled_location(self) -> None:
        self.tenant.time_slots_enabled = True
        self.tenant.save(update_fields=["time_slots_enabled"])
        self.location.time_slots_enabled = True
        self.location.save(update_fields=["time_slots_enabled"])
        resp = self.client.get(self.url)
        self.assertContains(resp, "Genereer blokken uit openingstijden")
        self.assertContains(resp, 'name="block_minutes"')


class CopyDayFormTests(MadeFlowTestCase):
    """Form-laag voor 'Neem over van [dag]' (COMMIT_4)."""

    def test_valid_coerces_weekdays(self) -> None:
        form = CopyDayForm(
            {"source_weekday": "1", "target_weekday": "2", "overwrite": "1"}, tenant=self.tenant
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["source_weekday"], 1)
        self.assertEqual(form.cleaned_data["target_weekday"], 2)
        self.assertTrue(form.cleaned_data["overwrite"])

    def test_invalid_source_weekday(self) -> None:
        form = CopyDayForm({"source_weekday": "8", "target_weekday": "2"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())


class CopyDayViewTests(MadeFlowTestCase):
    """View-integratie voor het overnemen van blokken tussen dagen."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "tijdsblokken"})
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel A")
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )

    def _count(self, weekday: int) -> int:
        return int(
            PickupSlot.objects.for_tenant(self.tenant)
            .filter(location=self.location, weekday=weekday)
            .count()
        )

    def test_copy_day_copies(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "copy_day",
                "location_id": self.location.id,
                "source_weekday": "1",
                "target_weekday": "2",
            },
        )
        self.assertEqual(self._count(2), 1)

    def test_same_day_is_noop(self) -> None:
        response = self.client.post(
            self.url,
            {
                "action": "copy_day",
                "location_id": self.location.id,
                "source_weekday": "1",
                "target_weekday": "1",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._count(1), 1)


class ReadSideContextTests(MadeFlowTestCase):
    """COMMIT_5: effectieve capaciteit + config-gap waarschuwingen in de context."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "tijdsblokken"})
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        # Maandag + dinsdag open; dinsdag krijgt bewust geen blokken (config-gap).
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel A",
            time_slots_enabled=True,
            opening_schedule={
                "1": {"open": True, "from": "08:00", "until": "12:00"},
                "2": {"open": True, "from": "08:00", "until": "12:00"},
                "3": {"open": False, "from": "", "until": ""},
                "4": {"open": False, "from": "", "until": ""},
                "5": {"open": False, "from": "", "until": ""},
                "6": {"open": False, "from": "", "until": ""},
                "7": {"open": False, "from": "", "until": ""},
            },
        )
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(8, 0),
            end_time=time(9, 0),
        )
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(9, 0),
            end_time=time(10, 0),
            capacity_override=8,
        )

    def _row(self) -> Any:
        rows = self.client.get(self.url).context["location_rows"]
        return next(r for r in rows if r["location"].id == self.location.id)

    def test_location_effective_capacity_inherited(self) -> None:
        row = self._row()
        self.assertEqual(row["effective_capacity"], 5)
        self.assertTrue(row["capacity_inherited"])

    def test_slot_effective_capacity_and_source(self) -> None:
        monday = self._row()["days"][0]
        inherited, overridden = monday["slots"]
        self.assertEqual(inherited.effective_capacity, 5)
        self.assertFalse(inherited.is_capacity_override)
        self.assertEqual(overridden.effective_capacity, 8)
        self.assertTrue(overridden.is_capacity_override)

    def test_warning_for_open_day_without_blocks(self) -> None:
        warnings = self._row()["warnings"]
        self.assertTrue(any("dinsdag" in w and "geen blokken" in w for w in warnings))

    def test_no_warning_renders_as_hint_not_error(self) -> None:
        # Waarschuwingen zijn informatief: ze verschijnen als form-hint, niet als een
        # blokkerende fout, en houden geen actie tegen.
        response = self.client.get(self.url)
        self.assertContains(response, "Let op:")


class QuickstartViewTests(MadeFlowTestCase):
    """COMMIT_7: een-klik startpunt bij een lege, ingeschakelde locatie."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "tijdsblokken"})
        self.tenant.time_slots_enabled = True
        self.tenant.save(update_fields=["time_slots_enabled"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel A",
            time_slots_enabled=True,
            opening_schedule=_MONDAY_OPEN_SCHEDULE,
        )

    def _row(self) -> Any:
        rows = self.client.get(self.url).context["location_rows"]
        return next(r for r in rows if r["location"].id == self.location.id)

    def test_show_quickstart_when_empty_and_open(self) -> None:
        self.assertTrue(self._row()["show_quickstart"])

    def test_no_quickstart_when_slots_exist(self) -> None:
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(8, 0),
            end_time=time(9, 0),
        )
        self.assertFalse(self._row()["show_quickstart"])

    def test_no_quickstart_without_opening_hours(self) -> None:
        self.location.opening_schedule = {}
        self.location.save(update_fields=["opening_schedule"])
        self.assertFalse(self._row()["show_quickstart"])

    def test_quickstart_fills_week_at_60(self) -> None:
        self.client.post(self.url, {"action": "quickstart", "location_id": self.location.id})
        # Maandag 08:00-12:00 @ 60 = 4 blokken.
        self.assertEqual(
            PickupSlot.objects.for_tenant(self.tenant)
            .filter(location=self.location, weekday=1)
            .count(),
            4,
        )

    def test_quickstart_does_not_overwrite_existing(self) -> None:
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(8, 0),
            end_time=time(9, 0),
        )
        self.client.post(self.url, {"action": "quickstart", "location_id": self.location.id})
        # Maandag had al een blok -> no-op, geen duplicaten.
        self.assertEqual(
            PickupSlot.objects.for_tenant(self.tenant)
            .filter(location=self.location, weekday=1)
            .count(),
            1,
        )


class PerLocationViewTests(MadeFlowTestCase):
    """View-integratie voor de 5 per-locatie acties."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "tijdsblokken"})
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel A")

    def test_toggle_location(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "toggle_location",
                "location_id": self.location.id,
                "time_slots_enabled": "on",
            },
        )
        self.location.refresh_from_db()
        self.assertTrue(self.location.time_slots_enabled)

    def test_toggle_location_keeps_capacity_override(self) -> None:
        # De locatie-toggle slaat alleen time_slots_enabled op (update_fields) en mag
        # de capaciteit-override niet wissen.
        self.location.slot_capacity_override = 7
        self.location.save(update_fields=["slot_capacity_override"])
        self.client.post(
            self.url,
            {
                "action": "toggle_location",
                "location_id": self.location.id,
                "time_slots_enabled": "on",
            },
        )
        self.location.refresh_from_db()
        self.assertTrue(self.location.time_slots_enabled)
        self.assertEqual(self.location.slot_capacity_override, 7)

    def test_update_location_capacity(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "update_location_capacity",
                "location_id": self.location.id,
                "slot_capacity_override": "10",
            },
        )
        self.location.refresh_from_db()
        self.assertEqual(self.location.slot_capacity_override, 10)

    def test_create_slot(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "create_slot",
                "location_id": self.location.id,
                "weekday": "1",
                "start_time": "09:00",
                "end_time": "10:00",
            },
        )
        self.assertTrue(
            PickupSlot.objects.for_tenant(self.tenant)
            .filter(location=self.location, weekday=1, start_time=time(9, 0))
            .exists()
        )

    def test_update_slot(self) -> None:
        slot = PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )
        self.client.post(
            self.url,
            {
                "action": "update_slot",
                "slot_id": slot.id,
                "weekday": "1",
                "start_time": "09:00",
                "end_time": "11:00",
            },
        )
        slot.refresh_from_db()
        self.assertEqual(slot.end_time, time(11, 0))

    def test_delete_slot(self) -> None:
        slot = PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )
        self.client.post(self.url, {"action": "delete_slot", "slot_id": slot.id})
        self.assertFalse(PickupSlot.objects.filter(pk=slot.id).exists())

    def test_create_slot_empty_times_no_create(self) -> None:
        response = self.client.post(
            self.url,
            {"action": "create_slot", "location_id": self.location.id, "weekday": "1"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).count(), 0)

    def test_per_location_action_redirects_to_tab(self) -> None:
        response = self.client.post(
            self.url,
            {
                "action": "toggle_location",
                "location_id": self.location.id,
                "time_slots_enabled": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], self.url)

    def test_non_staff_denied(self) -> None:
        outsider = get_user_model().objects.create_user(
            username="outsider2", password="outsiderpass"
        )
        client = self.client_class()
        client.login(username="outsider2", password="outsiderpass")
        response = client.post(
            self.url,
            {
                "action": "toggle_location",
                "location_id": self.location.id,
                "time_slots_enabled": "on",
            },
        )
        self.assertNotEqual(response.status_code, 200)
        self.location.refresh_from_db()
        self.assertFalse(self.location.time_slots_enabled)


class PerLocationIsolationTests(TwoTenantTestCase):
    """Cross-tenant: tenant A kan tenant B's locatie/slot niet raken."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "tijdsblokken"})
        self.other_location = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Winkel B"
        )
        self.other_slot = PickupSlot.objects.create(
            tenant=self.other_tenant,
            location=self.other_location,
            weekday=1,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )

    def test_cannot_toggle_other_tenant_location(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "toggle_location",
                "location_id": self.other_location.id,
                "time_slots_enabled": "on",
            },
        )
        self.other_location.refresh_from_db()
        self.assertFalse(self.other_location.time_slots_enabled)

    def test_cannot_delete_other_tenant_slot(self) -> None:
        self.client.post(self.url, {"action": "delete_slot", "slot_id": self.other_slot.id})
        self.assertTrue(PickupSlot.objects.filter(pk=self.other_slot.id).exists())

    def test_cannot_generate_for_other_tenant_location(self) -> None:
        before = PickupSlot.objects.for_tenant(self.other_tenant).count()
        self.client.post(
            self.url,
            {
                "action": "generate_slots",
                "location_id": self.other_location.id,
                "block_minutes": "60",
            },
        )
        self.assertEqual(PickupSlot.objects.for_tenant(self.other_tenant).count(), before)


class TijdsblokkenBezettingRenderTests(MadeFlowTestCase):
    """Het bezettingsoverzicht rendert in de tijdsblokken-tab (COMMIT_7c)."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "tijdsblokken"})
        self.tenant.time_slots_enabled = True
        self.tenant.save(update_fields=["time_slots_enabled"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True
        )
        # Blokken op alle weekdagen, zodat er ongeacht "vandaag" rijen zijn.
        for weekday in range(1, 8):
            PickupSlot.objects.create(
                tenant=self.tenant,
                location=self.location,
                weekday=weekday,
                start_time=time(9, 0),
                end_time=time(10, 0),
            )

    def test_bezetting_renders_as_klant_preview(self) -> None:
        # COMMIT_6: dezelfde tabel, herframed als klant-blik. Lege blokken = "nog plek".
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Zo kiest je klant straks")
        self.assertContains(resp, "occ-cell")
        self.assertContains(resp, "nog plek")

    def test_full_block_shows_vol_label(self) -> None:
        # Capaciteit 1 + 1 bestelling op een blok = vol -> klant ziet "vol".
        self.location.slot_capacity_override = 1
        self.location.save(update_fields=["slot_capacity_override"])
        tomorrow = timezone.localdate() + timedelta(days=1)
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            total=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            fulfilment_type="pickup",
            order_date=timezone.now(),
            pickup_location=self.location,
            pickup_date=tomorrow,
            pickup_time_start=time(9, 0),
        )
        resp = self.client.get(self.url)
        self.assertContains(resp, "occ-full")
        self.assertContains(resp, "klant kan dit blok niet kiezen")
