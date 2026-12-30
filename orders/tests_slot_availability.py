"""Tests voor de slot-availability lees-service (orders/services/slot_availability.py)."""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, PickupLocation, PickupSlot
from orders.services import slot_hold
from orders.services.slot_availability import full_booked_dates, list_slots_for


class ListSlotsForTests(TwoTenantTestCase):
    """Beschikbaarheid combineert config + usage + holds, met feature-gates."""

    SLOT_DATE = date(2026, 6, 8)  # maandag (isoweekday 1)
    SLOT_START = time(10, 0)

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True
        )
        self.slot = PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=self.SLOT_START,
            end_time=time(11, 0),
        )

    def _make_order(self, *, status: str = "processing") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_date=self.SLOT_DATE,
            pickup_location=self.location,
            pickup_time_start=self.SLOT_START,
        )

    def test_returns_slot_with_full_capacity(self) -> None:
        slots = list_slots_for(self.tenant, self.location, self.SLOT_DATE)
        self.assertEqual(len(slots), 1)
        self.assertEqual(slots[0]["start"], self.SLOT_START)
        self.assertEqual(slots[0]["available_count"], 5)
        self.assertFalse(slots[0]["is_full"])

    def test_usage_reduces_available_count(self) -> None:
        self._make_order()
        self._make_order()
        slots = list_slots_for(self.tenant, self.location, self.SLOT_DATE)
        self.assertEqual(slots[0]["available_count"], 3)

    def test_holds_reduce_available_count(self) -> None:
        slot_hold.claim_hold(self.tenant, self.location, self.SLOT_DATE, self.SLOT_START, "s1")
        slots = list_slots_for(self.tenant, self.location, self.SLOT_DATE)
        self.assertEqual(slots[0]["available_count"], 4)

    def test_full_when_capacity_reached(self) -> None:
        for _ in range(5):
            self._make_order()
        slots = list_slots_for(self.tenant, self.location, self.SLOT_DATE)
        self.assertEqual(slots[0]["available_count"], 0)
        self.assertTrue(slots[0]["is_full"])

    def test_empty_when_tenant_feature_off(self) -> None:
        self.tenant.time_slots_enabled = False
        self.tenant.save(update_fields=["time_slots_enabled"])
        self.assertEqual(list_slots_for(self.tenant, self.location, self.SLOT_DATE), [])

    def test_empty_when_location_feature_off(self) -> None:
        self.location.time_slots_enabled = False
        self.location.save(update_fields=["time_slots_enabled"])
        self.assertEqual(list_slots_for(self.tenant, self.location, self.SLOT_DATE), [])

    def test_cancelled_order_not_counted(self) -> None:
        self._make_order(status="cancelled")
        slots = list_slots_for(self.tenant, self.location, self.SLOT_DATE)
        self.assertEqual(slots[0]["available_count"], 5)

    def test_tenant_isolation(self) -> None:
        other_location = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Winkel B", time_slots_enabled=True
        )
        self.other_tenant.time_slots_enabled = True
        self.other_tenant.save(update_fields=["time_slots_enabled"])
        # Tenant B heeft geen slot op maandag -> lege lijst, los van tenant A.
        self.assertEqual(list_slots_for(self.other_tenant, other_location, self.SLOT_DATE), [])


class FullBookedDatesTests(MadeFlowTestCase):
    """full_booked_dates: dag is vol als ALLE blokken vol zijn (bevestigde orders)."""

    SLOT_DATE = date(2026, 6, 8)  # maandag (isoweekday 1)

    def setUp(self) -> None:
        super().setUp()
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True
        )
        self.starts = [time(9, 0), time(10, 0)]
        for start in self.starts:
            PickupSlot.objects.create(
                tenant=self.tenant,
                location=self.location,
                weekday=1,
                start_time=start,
                end_time=time(start.hour + 1, 0),
            )

    def _fill(self, start: time, n: int) -> None:
        for _ in range(n):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="processing",
                order_date=timezone.now(),
                total=Decimal("5.00"),
                pickup_date=self.SLOT_DATE,
                pickup_location=self.location,
                pickup_time_start=start,
            )

    def test_day_full_when_all_slots_full(self) -> None:
        self._fill(time(9, 0), 5)
        self._fill(time(10, 0), 5)
        result = full_booked_dates(self.tenant, self.location, [self.SLOT_DATE])
        self.assertEqual(result, {self.SLOT_DATE: "Volgeboekt"})

    def test_day_not_full_when_one_slot_has_room(self) -> None:
        self._fill(time(9, 0), 5)
        self._fill(time(10, 0), 4)  # nog 1 plek
        self.assertEqual(full_booked_dates(self.tenant, self.location, [self.SLOT_DATE]), {})

    def test_cancelled_orders_do_not_fill(self) -> None:
        self._fill(time(9, 0), 5)
        self._fill(time(10, 0), 4)
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="cancelled",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=self.SLOT_DATE,
            pickup_location=self.location,
            pickup_time_start=time(10, 0),
        )
        self.assertEqual(full_booked_dates(self.tenant, self.location, [self.SLOT_DATE]), {})

    def test_empty_when_feature_off(self) -> None:
        self._fill(time(9, 0), 5)
        self._fill(time(10, 0), 5)
        self.location.time_slots_enabled = False
        self.location.save(update_fields=["time_slots_enabled"])
        self.assertEqual(full_booked_dates(self.tenant, self.location, [self.SLOT_DATE]), {})

    def test_day_without_slots_never_full(self) -> None:
        # zondag (weekday 7) heeft geen blokken -> nooit "vol"
        sunday = date(2026, 6, 14)
        self.assertEqual(full_booked_dates(self.tenant, self.location, [sunday]), {})
