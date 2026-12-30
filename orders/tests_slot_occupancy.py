"""Tests voor het bezettingsoverzicht (orders/services/slot_occupancy.py, COMMIT_7c)."""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation, PickupSlot
from orders.services.slot_occupancy import upcoming_occupancy


class UpcomingOccupancyTests(MadeFlowTestCase):
    TODAY = date(2026, 6, 8)  # maandag (isoweekday 1)

    def setUp(self) -> None:
        super().setUp()
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True
        )
        for start, end in ((time(9, 0), time(10, 0)), (time(10, 0), time(11, 0))):
            PickupSlot.objects.create(
                tenant=self.tenant,
                location=self.location,
                weekday=1,
                start_time=start,
                end_time=end,
            )

    def _fill(self, day: date, start: time, n: int) -> None:
        for _ in range(n):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="processing",
                order_date=timezone.now(),
                total=Decimal("5.00"),
                pickup_date=day,
                pickup_location=self.location,
                pickup_time_start=start,
            )

    def test_columns_and_rows(self) -> None:
        result = upcoming_occupancy(self.tenant, self.location, self.TODAY)
        self.assertEqual(result["slot_times"], ["09:00", "10:00"])
        # In een venster van 14 dagen vanaf ma 8 jun vallen 2 maandagen (8 + 15).
        self.assertEqual(len(result["rows"]), 2)
        self.assertTrue(result["rows"][0]["is_today"])

    def test_cell_statuses(self) -> None:
        self._fill(self.TODAY, time(9, 0), 5)  # vol
        self._fill(self.TODAY, time(10, 0), 4)  # bijna vol
        cells = upcoming_occupancy(self.tenant, self.location, self.TODAY)["rows"][0]["cells"]
        self.assertEqual(cells[0], {"usage": 5, "capacity": 5, "status": "full"})
        self.assertEqual(cells[1], {"usage": 4, "capacity": 5, "status": "warn"})

    def test_ok_status_when_room(self) -> None:
        self._fill(self.TODAY, time(9, 0), 1)
        cells = upcoming_occupancy(self.tenant, self.location, self.TODAY)["rows"][0]["cells"]
        self.assertEqual(cells[0]["status"], "ok")

    def test_missing_slot_is_none_cell(self) -> None:
        # Voeg een blok toe dat alleen op dinsdag bestaat -> kolom bestaat, maar op
        # maandag-rijen is die cel None.
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=2,
            start_time=time(14, 0),
            end_time=time(15, 0),
        )
        result = upcoming_occupancy(self.tenant, self.location, self.TODAY)
        self.assertIn("14:00", result["slot_times"])
        monday_row = result["rows"][0]
        self.assertIsNone(monday_row["cells"][result["slot_times"].index("14:00")])

    def test_empty_when_feature_off(self) -> None:
        self.location.time_slots_enabled = False
        self.location.save(update_fields=["time_slots_enabled"])
        self.assertEqual(
            upcoming_occupancy(self.tenant, self.location, self.TODAY),
            {"slot_times": [], "rows": []},
        )
