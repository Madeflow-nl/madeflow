"""Tests voor de slot-display helpers (orders/services/slot_display.py)."""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation, PickupSlot
from orders.services.slot_display import build_slot_lookup, format_pickup_time_window


class SlotDisplayTests(MadeFlowTestCase):
    """build_slot_lookup + format_pickup_time_window."""

    SLOT_DATE = date(2026, 6, 8)  # maandag (isoweekday 1)

    def setUp(self) -> None:
        super().setUp()
        self.tenant.time_slots_enabled = True
        self.tenant.save(update_fields=["time_slots_enabled"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True
        )
        self.slot = PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(10, 0),
            end_time=time(11, 0),
        )

    def _order(self, *, start: time | None = time(10, 0), with_location: bool = True) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=self.SLOT_DATE,
            pickup_location=self.location if with_location else None,
            pickup_time_start=start,
        )

    def test_build_slot_lookup(self) -> None:
        lookup = build_slot_lookup(self.tenant)
        self.assertEqual(lookup[(self.location.id, 1, time(10, 0))], time(11, 0))

    def test_build_slot_lookup_empty_when_feature_off(self) -> None:
        self.tenant.time_slots_enabled = False
        self.tenant.save(update_fields=["time_slots_enabled"])
        self.assertEqual(build_slot_lookup(self.tenant), {})

    def test_format_no_slot_returns_empty(self) -> None:
        order = self._order(start=None)
        self.assertEqual(format_pickup_time_window(order, build_slot_lookup(self.tenant)), "")

    def test_format_with_matching_slot(self) -> None:
        order = self._order()
        self.assertEqual(
            format_pickup_time_window(order, build_slot_lookup(self.tenant)), "10:00–11:00"
        )

    def test_format_fallback_when_slot_deleted(self) -> None:
        order = self._order()
        self.slot.delete()  # slot weg na plaatsing -> fallback op alleen start
        self.assertEqual(format_pickup_time_window(order, build_slot_lookup(self.tenant)), "10:00")
