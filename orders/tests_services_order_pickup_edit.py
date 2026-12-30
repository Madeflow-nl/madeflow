"""Regressies voor het gezamenlijke einddoel van een afhaalwijziging."""

from __future__ import annotations

from datetime import date, time

from django.utils import timezone

from core.models import AuditLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation, PickupSlot
from orders.services.order_edit import update_pickup_date, update_pickup_location
from orders.services.slot_capacity import SlotFullError


class PickupDestinationTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.default_slot_capacity = 1
        self.tenant.save(update_fields=["default_slot_capacity"])
        self.day = date(2026, 5, 11)
        self.target_day = date(2026, 5, 18)
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel A")
        self.target_location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel B")
        for location in (self.location, self.target_location):
            PickupSlot.objects.create(
                tenant=self.tenant,
                location=location,
                weekday=1,
                start_time=time(10),
                end_time=time(11),
            )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            total=0,
            status="processing",
            order_date=timezone.now(),
            pickup_date=self.day,
            pickup_location=self.location,
            pickup_time_start=time(10),
        )

    def _occupy(self, *, move_date: bool) -> None:
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            total=0,
            status="processing",
            order_date=timezone.now(),
            pickup_date=self.target_day if move_date else self.day,
            pickup_location=self.location if move_date else self.target_location,
            pickup_time_start=time(10),
        )

    def test_date_move_cannot_keep_time_in_full_destination(self) -> None:
        self._occupy(move_date=True)
        with self.assertRaises(SlotFullError):
            update_pickup_date(self.order, self.target_day, self.tenant, send_customer_mail=False)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, self.day)
        self.assertFalse(
            AuditLog.objects.filter(tenant=self.tenant, target_id=self.order.pk).exists()
        )

    def test_location_move_cannot_keep_time_in_full_destination(self) -> None:
        self._occupy(move_date=False)
        with self.assertRaises(SlotFullError):
            update_pickup_location(self.order, self.target_location, self.tenant)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_location, self.location)

    def test_eigen_order_telt_niet_dubbel_en_noop_blijft_mogelijk(self) -> None:
        from orders.services.order_pickup_edit import update_pickup_details
        from orders.services.order_slot_edit import validate_pickup_destination

        validate_pickup_destination(
            self.order,
            tenant=self.tenant,
            location=self.location,
            pickup_date=self.day,
            slot_start=time(10),
        )
        self.assertFalse(update_pickup_details(self.order, tenant=self.tenant, new_date=self.day))
