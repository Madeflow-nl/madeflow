"""Tests voor de PickupSlot beheer-service (orders/services/slot_admin.py)."""

from __future__ import annotations

from datetime import time

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from core.test_base import TwoTenantTestCase
from orders.models import PickupLocation, PickupSlot
from orders.services import slot_admin


def _schedule(**open_days: tuple[str, str]) -> dict[str, dict[str, object]]:
    """Bouw een volledige opening_schedule (keys 1-7), open alleen voor de meegegeven dagen.

    Gebruik bv. ``_schedule(**{"1": ("08:00", "12:00")})`` voor maandag open 08-12.
    """
    schedule: dict[str, dict[str, object]] = {}
    for num in range(1, 8):
        key = str(num)
        if key in open_days:
            schedule[key] = {"open": True, "from": open_days[key][0], "until": open_days[key][1]}
        else:
            schedule[key] = {"open": False, "from": "", "until": ""}
    return schedule


class SlotAdminServiceTests(TwoTenantTestCase):
    """Pure service-laag: create/update/delete/toggle + fail-closed validatie."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel A")

    def test_create_slot(self) -> None:
        slot = slot_admin.create_slot(self.tenant, self.location, 1, time(9, 0), time(10, 0))
        self.assertEqual(slot.weekday, 1)
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).count(), 1)

    def test_create_slot_rejects_invalid_window(self) -> None:
        with self.assertRaises(ValidationError):
            slot_admin.create_slot(self.tenant, self.location, 1, time(10, 0), time(10, 0))

    def test_create_slot_rejects_overlap(self) -> None:
        slot_admin.create_slot(self.tenant, self.location, 1, time(9, 0), time(10, 0))
        with self.assertRaises(ValidationError):
            slot_admin.create_slot(self.tenant, self.location, 1, time(9, 30), time(10, 30))

    def test_create_slot_adjacent_is_allowed(self) -> None:
        slot_admin.create_slot(self.tenant, self.location, 1, time(9, 0), time(10, 0))
        slot_admin.create_slot(self.tenant, self.location, 1, time(10, 0), time(11, 0))
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).count(), 2)

    def test_create_slot_other_weekday_no_overlap(self) -> None:
        slot_admin.create_slot(self.tenant, self.location, 1, time(9, 0), time(10, 0))
        slot_admin.create_slot(self.tenant, self.location, 2, time(9, 0), time(10, 0))
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).count(), 2)

    def test_update_slot(self) -> None:
        slot = slot_admin.create_slot(self.tenant, self.location, 1, time(9, 0), time(10, 0))
        slot_admin.update_slot(slot, 1, time(9, 0), time(11, 0))
        slot.refresh_from_db()
        self.assertEqual(slot.end_time, time(11, 0))

    def test_update_slot_overlap_excludes_self(self) -> None:
        slot = slot_admin.create_slot(self.tenant, self.location, 1, time(9, 0), time(10, 0))
        # Bijwerken naar overlappend met zichzelf mag (zelfde blok uitgesloten).
        slot_admin.update_slot(slot, 1, time(9, 0), time(10, 30))
        slot.refresh_from_db()
        self.assertEqual(slot.end_time, time(10, 30))

    def test_update_slot_overlap_with_other_fails(self) -> None:
        first = slot_admin.create_slot(self.tenant, self.location, 1, time(9, 0), time(10, 0))
        second = slot_admin.create_slot(self.tenant, self.location, 1, time(11, 0), time(12, 0))
        with self.assertRaises(ValidationError):
            slot_admin.update_slot(second, 1, time(9, 30), time(11, 30))
        first.refresh_from_db()
        self.assertEqual(first.end_time, time(10, 0))

    def test_delete_slot(self) -> None:
        slot = slot_admin.create_slot(self.tenant, self.location, 1, time(9, 0), time(10, 0))
        slot_admin.delete_slot(slot)
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).count(), 0)

    def test_toggle_location_slots(self) -> None:
        self.assertFalse(self.location.time_slots_enabled)
        slot_admin.toggle_location_slots(self.location, True)
        self.location.refresh_from_db()
        self.assertTrue(self.location.time_slots_enabled)


class SlotsForWindowTests(SimpleTestCase):
    """Pure rekenkern slots_for_window: geen DB nodig."""

    def test_hourly_full_window(self) -> None:
        blocks = slot_admin.slots_for_window("08:00", "17:00", 60)
        self.assertEqual(len(blocks), 9)
        self.assertEqual(blocks[0], (time(8, 0), time(9, 0)))
        self.assertEqual(blocks[-1], (time(16, 0), time(17, 0)))

    def test_hourly_with_rest_block(self) -> None:
        blocks = slot_admin.slots_for_window("08:00", "17:30", 60)
        self.assertEqual(len(blocks), 10)
        self.assertEqual(blocks[-1], (time(17, 0), time(17, 30)))

    def test_half_hour_blocks(self) -> None:
        blocks = slot_admin.slots_for_window("08:00", "17:00", 30)
        self.assertEqual(len(blocks), 18)

    def test_ninety_minute_blocks_divide_exactly(self) -> None:
        # 540 min / 90 = 6 precies, dus geen restblok (de spec-tekst "6 + restblok"
        # was een rekenfout; het restblok-gedrag dekken de niet-deelbare cases af).
        blocks = slot_admin.slots_for_window("08:00", "17:00", 90)
        self.assertEqual(len(blocks), 6)
        self.assertEqual(blocks[-1], (time(15, 30), time(17, 0)))

    def test_block_larger_than_window_yields_one_rest_block(self) -> None:
        blocks = slot_admin.slots_for_window("08:00", "08:45", 60)
        self.assertEqual(blocks, [(time(8, 0), time(8, 45))])

    def test_invalid_block_minutes_raises(self) -> None:
        with self.assertRaises(ValidationError):
            slot_admin.slots_for_window("08:00", "17:00", 45)

    def test_non_positive_window_is_empty(self) -> None:
        self.assertEqual(slot_admin.slots_for_window("17:00", "17:00", 60), [])


class GenerateSlotsServiceTests(TwoTenantTestCase):
    """Persist-laag generate_slots_for_day / _for_week."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel A",
            opening_schedule=_schedule(**{"1": ("08:00", "12:00"), "3": ("08:00", "10:00")}),
        )

    def test_generate_day_creates_blocks(self) -> None:
        created = slot_admin.generate_slots_for_day(self.tenant, self.location, 1, 60)
        self.assertEqual(len(created), 4)
        self.assertTrue(all(slot.capacity_override is None for slot in created))

    def test_generate_day_closed_returns_empty(self) -> None:
        created = slot_admin.generate_slots_for_day(self.tenant, self.location, 2, 60)
        self.assertEqual(created, [])
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).filter(weekday=2).count(), 0)

    def test_generate_day_empty_schedule_returns_empty(self) -> None:
        bare = PickupLocation.objects.create(tenant=self.tenant, name="Winkel Leeg")
        self.assertEqual(slot_admin.generate_slots_for_day(self.tenant, bare, 1, 60), [])

    def test_generate_day_invalid_block_minutes_raises(self) -> None:
        with self.assertRaises(ValidationError):
            slot_admin.generate_slots_for_day(self.tenant, self.location, 1, 45)
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).count(), 0)

    def test_generate_day_no_overwrite_is_noop_when_blocks_exist(self) -> None:
        slot_admin.generate_slots_for_day(self.tenant, self.location, 1, 60)
        # Tweede generate zonder overwrite: dag heeft al blokken, dus geen dubbele.
        created = slot_admin.generate_slots_for_day(self.tenant, self.location, 1, 60)
        self.assertEqual(created, [])
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).filter(weekday=1).count(), 4)

    def test_generate_day_overwrite_replaces(self) -> None:
        slot_admin.generate_slots_for_day(self.tenant, self.location, 1, 60)  # 4 blokken
        created = slot_admin.generate_slots_for_day(
            self.tenant, self.location, 1, 30, overwrite=True
        )
        self.assertEqual(len(created), 8)  # 08:00-12:00 @ 30 = 8 blokken
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).filter(weekday=1).count(), 8)

    def test_generate_week_fills_open_days_only(self) -> None:
        created = slot_admin.generate_slots_for_week(self.tenant, self.location, 60)
        # Maandag (08-12 = 4) + woensdag (08-10 = 2) = 6 blokken, rest gesloten.
        self.assertEqual(len(created), 6)
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).filter(weekday=1).count(), 4)
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).filter(weekday=3).count(), 2)
        self.assertEqual(PickupSlot.objects.for_tenant(self.tenant).filter(weekday=2).count(), 0)

    def test_generate_week_overwrite_keeps_manual_blocks_on_closed_days(self) -> None:
        # Handmatig blok op een gesloten dag (dinsdag): moet blijven staan.
        manual = slot_admin.create_slot(self.tenant, self.location, 2, time(9, 0), time(10, 0))
        slot_admin.generate_slots_for_week(self.tenant, self.location, 60, overwrite=True)
        self.assertTrue(PickupSlot.objects.filter(pk=manual.pk).exists())

    def test_generate_isolated_to_tenant(self) -> None:
        slot_admin.generate_slots_for_week(self.tenant, self.location, 60)
        self.assertEqual(PickupSlot.objects.for_tenant(self.other_tenant).count(), 0)


class CopySlotsServiceTests(TwoTenantTestCase):
    """Persist-laag copy_slots_from_day."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel A")
        # Bron = maandag (1): twee blokken, één met capacity_override.
        slot_admin.create_slot(self.tenant, self.location, 1, time(9, 0), time(10, 0), 7)
        slot_admin.create_slot(self.tenant, self.location, 1, time(10, 0), time(11, 0))

    def _slots(self, weekday: int) -> list[PickupSlot]:
        return list(
            PickupSlot.objects.for_tenant(self.tenant)
            .filter(location=self.location, weekday=weekday)
            .order_by("start_time")
        )

    def test_copy_into_empty_day(self) -> None:
        created = slot_admin.copy_slots_from_day(self.tenant, self.location, 1, 2)
        self.assertEqual(len(created), 2)
        target = self._slots(2)
        self.assertEqual(target[0].start_time, time(9, 0))
        self.assertEqual(target[0].capacity_override, 7)
        self.assertIsNone(target[1].capacity_override)

    def test_same_day_is_noop(self) -> None:
        created = slot_admin.copy_slots_from_day(self.tenant, self.location, 1, 1)
        self.assertEqual(created, [])
        self.assertEqual(len(self._slots(1)), 2)  # bron intact

    def test_copy_into_filled_day_without_overwrite_is_noop(self) -> None:
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=2,
            start_time=time(14, 0),
            end_time=time(15, 0),
        )
        created = slot_admin.copy_slots_from_day(self.tenant, self.location, 1, 2)
        self.assertEqual(created, [])
        target = self._slots(2)
        self.assertEqual(len(target), 1)
        self.assertEqual(target[0].start_time, time(14, 0))  # ongemoeid

    def test_copy_into_filled_day_with_overwrite_replaces(self) -> None:
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=2,
            start_time=time(14, 0),
            end_time=time(15, 0),
        )
        created = slot_admin.copy_slots_from_day(self.tenant, self.location, 1, 2, overwrite=True)
        self.assertEqual(len(created), 2)
        self.assertEqual([s.start_time for s in self._slots(2)], [time(9, 0), time(10, 0)])

    def test_empty_source_overwrite_empties_target(self) -> None:
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=2,
            start_time=time(14, 0),
            end_time=time(15, 0),
        )
        # Bron = woensdag (3) is leeg.
        created = slot_admin.copy_slots_from_day(self.tenant, self.location, 3, 2, overwrite=True)
        self.assertEqual(created, [])
        self.assertEqual(self._slots(2), [])

    def test_copy_isolated_to_tenant(self) -> None:
        PickupLocation.objects.create(tenant=self.other_tenant, name="Winkel B")
        slot_admin.copy_slots_from_day(self.tenant, self.location, 1, 2)
        self.assertEqual(PickupSlot.objects.for_tenant(self.other_tenant).count(), 0)
