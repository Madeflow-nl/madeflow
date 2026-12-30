"""Tests voor de capaciteit-cascade service (orders/services/slot_capacity.py)."""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.services.slot_capacity import (
    count_slot_usage,
    get_effective_capacity,
    is_slot_available,
)


class GetEffectiveCapacityTests(TwoTenantTestCase):
    """Pure-functie cascade: slot -> location -> tenant-default."""

    def test_slot_override_wins(self) -> None:
        self.assertEqual(get_effective_capacity(5, 8, 12), 12)

    def test_location_override_when_slot_none(self) -> None:
        self.assertEqual(get_effective_capacity(5, 8, None), 8)

    def test_tenant_default_when_both_none(self) -> None:
        self.assertEqual(get_effective_capacity(5, None, None), 5)

    def test_all_none_raises(self) -> None:
        with self.assertRaises(ValueError):
            get_effective_capacity(None, None, None)  # type: ignore[arg-type]


class CountSlotUsageTests(TwoTenantTestCase):
    """DB-counter voor bezetting van een blok, tenant-gescoped."""

    SLOT_DATE = date(2026, 6, 8)
    SLOT_START = time(10, 0)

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

    def _make_order(
        self,
        *,
        tenant: Tenant | None = None,
        location: PickupLocation | None = None,
        customer: Customer | None = None,
        status: str = "processing",
        pickup_time_start: time | None = SLOT_START,
    ) -> Order:
        return Order.objects.create(
            tenant=tenant or self.tenant,
            customer=customer or self.customer,
            status=status,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_date=self.SLOT_DATE,
            pickup_location=location or self.location,
            pickup_time_start=pickup_time_start,
        )

    def test_counts_orders_in_slot(self) -> None:
        for _ in range(3):
            self._make_order()
        self.assertEqual(
            count_slot_usage(self.tenant, self.location, self.SLOT_DATE, self.SLOT_START),
            3,
        )

    def test_cancelled_orders_excluded(self) -> None:
        self._make_order()
        self._make_order()
        self._make_order(status="cancelled")
        self.assertEqual(
            count_slot_usage(self.tenant, self.location, self.SLOT_DATE, self.SLOT_START),
            2,
        )

    def test_null_pickup_time_not_counted(self) -> None:
        self._make_order()
        self._make_order(pickup_time_start=None)
        self.assertEqual(
            count_slot_usage(self.tenant, self.location, self.SLOT_DATE, self.SLOT_START),
            1,
        )

    def test_tenant_isolation(self) -> None:
        self._make_order()
        self._make_order(
            tenant=self.other_tenant,
            location=self.other_location,
            customer=self.other_customer,
        )
        self.assertEqual(
            count_slot_usage(self.tenant, self.location, self.SLOT_DATE, self.SLOT_START),
            1,
        )
        self.assertEqual(
            count_slot_usage(
                self.other_tenant, self.other_location, self.SLOT_DATE, self.SLOT_START
            ),
            1,
        )

    def test_tenant_none_raises(self) -> None:
        with self.assertRaises(ValueError):
            count_slot_usage(None, self.location, self.SLOT_DATE, self.SLOT_START)  # type: ignore[arg-type]


class IsSlotAvailableTests(TwoTenantTestCase):
    """Pure-functie: usage + holds tegen capaciteit."""

    def test_room_left(self) -> None:
        self.assertTrue(is_slot_available(capacity=5, usage_count=3, hold_count=1))

    def test_full_with_hold(self) -> None:
        self.assertFalse(is_slot_available(capacity=5, usage_count=4, hold_count=1))

    def test_full_on_usage_alone(self) -> None:
        self.assertFalse(is_slot_available(capacity=5, usage_count=5, hold_count=0))
