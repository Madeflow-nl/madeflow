"""Tests voor de tijdslot-pill in de order-quickview (COMMIT_7b)."""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation, PickupSlot


class QuickviewSlotPillTests(MadeFlowTestCase):
    SLOT_DATE = date(2026, 6, 8)  # maandag

    def setUp(self) -> None:
        super().setUp()
        self.tenant.time_slots_enabled = True
        self.tenant.save(update_fields=["time_slots_enabled"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True
        )
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(10, 0),
            end_time=time(11, 0),
        )

    def _order(self, **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("5.00"),
            "fulfilment_type": "pickup",
            "pickup_date": self.SLOT_DATE,
            "pickup_location": self.location,
            "pickup_time_start": time(10, 0),
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def _quickview(self, order: Order) -> str:
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        return self.client.get(url).content.decode()

    def test_pill_present_for_pickup_with_slot(self) -> None:
        html = self._quickview(self._order())
        self.assertIn("10:00–11:00", html)

    def test_no_pill_for_pickup_without_slot(self) -> None:
        html = self._quickview(self._order(pickup_time_start=None))
        self.assertNotIn("order-time-pill", html)

    def test_no_pill_for_delivery(self) -> None:
        order = self._order(
            fulfilment_type="delivery",
            pickup_date=None,
            pickup_location=None,
            pickup_time_start=None,
            delivery_date=self.SLOT_DATE,
        )
        self.assertNotIn("order-time-pill", self._quickview(order))
