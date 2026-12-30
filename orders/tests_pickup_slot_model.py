"""Model-laag tests voor PickupSlot en Order.pickup_time_start."""

from __future__ import annotations

from datetime import time
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order, PickupLocation, PickupSlot


class PickupSlotModelTests(TwoTenantTestCase):
    """Happy path, validatie en tenant-isolatie voor PickupSlot."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel A",
        )
        self.other_location = PickupLocation.objects.create(
            tenant=self.other_tenant,
            name="Winkel B",
        )

    def test_create_and_str(self) -> None:
        """Een geldig blok kan worden aangemaakt en heeft een leesbare str."""
        slot = PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=PickupSlot.MONDAY,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )
        self.assertEqual(str(slot), "Maandag 09:00-10:00")
        self.assertIsNone(slot.capacity_override)

    def test_tenant_isolation(self) -> None:
        """for_tenant levert alleen de slots van de opgegeven tenant."""
        own = PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=PickupSlot.MONDAY,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )
        PickupSlot.objects.create(
            tenant=self.other_tenant,
            location=self.other_location,
            weekday=PickupSlot.MONDAY,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )

        own_slots = list(PickupSlot.objects.for_tenant(self.tenant))
        self.assertEqual(own_slots, [own])

        other_slots = PickupSlot.objects.for_tenant(self.other_tenant)
        self.assertNotIn(own, other_slots)

    def test_weekday_out_of_range_fails(self) -> None:
        """weekday buiten 1-7 faalt op de choices-validatie."""
        for invalid_weekday in (0, 8):
            slot = PickupSlot(
                tenant=self.tenant,
                location=self.location,
                weekday=invalid_weekday,
                start_time=time(9, 0),
                end_time=time(10, 0),
            )
            with self.assertRaises(ValidationError):
                slot.full_clean()

    def test_start_must_be_before_end(self) -> None:
        """start_time >= end_time faalt op clean()."""
        slot = PickupSlot(
            tenant=self.tenant,
            location=self.location,
            weekday=PickupSlot.MONDAY,
            start_time=time(10, 0),
            end_time=time(10, 0),
        )
        with self.assertRaises(ValidationError):
            slot.clean()

        later = PickupSlot(
            tenant=self.tenant,
            location=self.location,
            weekday=PickupSlot.MONDAY,
            start_time=time(11, 0),
            end_time=time(10, 0),
        )
        with self.assertRaises(ValidationError):
            later.clean()


class OrderPickupTimeStartTests(TwoTenantTestCase):
    """Order.pickup_time_start gedrag (TimeField, geen FK)."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel A",
        )

    def _make_order(self, **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("10.90"),
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def test_pickup_time_start_defaults_to_null(self) -> None:
        """Zonder waarde blijft pickup_time_start NULL (delivery / geen voorkeur)."""
        order = self._make_order()
        order.refresh_from_db()
        self.assertIsNone(order.pickup_time_start)

    def test_slot_delete_leaves_order_untouched(self) -> None:
        """Een PickupSlot verwijderen raakt Order.pickup_time_start niet (geen CASCADE)."""
        slot = PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=PickupSlot.MONDAY,
            start_time=time(10, 0),
            end_time=time(11, 0),
        )
        order = self._make_order(
            pickup_date=timezone.now().date(),
            pickup_location=self.location,
            pickup_time_start=slot.start_time,
        )

        slot.delete()

        order.refresh_from_db()
        self.assertEqual(order.pickup_time_start, time(10, 0))
        self.assertTrue(Order.objects.filter(pk=order.pk).exists())
