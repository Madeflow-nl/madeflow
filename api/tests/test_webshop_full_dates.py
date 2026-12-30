"""Tests voor volgeboekte dagen in checkout_config (COMMIT_6c).

Een dag waarvan alle tijdsblokken vol zijn, valt uit ``available_dates`` en
verschijnt in ``closed_dates`` met reden "Volgeboekt" (kalender grijst 'm uit).
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from typing import Any

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation, PickupSlot

URL = "/api/checkout-config/"


@override_settings(RATELIMIT_ENABLE=False)
class FullDateClosedTests(TestCase):
    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", is_active=True, time_slots_enabled=True
        )
        self.customer = Customer.objects.create(tenant=self.tenant, name="Klant", email="k@k.nl")

    def _config(self) -> dict[str, Any]:
        data: dict[str, Any] = self.client.get(URL, {"location": self.location.pk}).json()
        return data

    def test_full_date_moves_to_closed(self) -> None:
        # Pak een datum die nu beschikbaar is voor deze locatie.
        available = self._config()["available_dates"]
        self.assertTrue(available, "verwacht minstens 1 beschikbare datum")
        target = date.fromisoformat(available[0]["date"])
        weekday = target.isoweekday()

        # Twee blokken op die weekdag, beide volgeboekt op de doel-datum.
        for start, end in ((time(9, 0), time(10, 0)), (time(10, 0), time(11, 0))):
            PickupSlot.objects.create(
                tenant=self.tenant,
                location=self.location,
                weekday=weekday,
                start_time=start,
                end_time=end,
            )
            for _ in range(5):
                Order.objects.create(
                    tenant=self.tenant,
                    customer=self.customer,
                    status="processing",
                    order_date=timezone.now(),
                    total=Decimal("5.00"),
                    pickup_date=target,
                    pickup_location=self.location,
                    pickup_time_start=start,
                )

        data = self._config()
        avail_dates = {d["date"] for d in data["available_dates"]}
        closed = {d["date"]: d["reason"] for d in data["closed_dates"]}
        self.assertNotIn(target.isoformat(), avail_dates)
        self.assertEqual(closed.get(target.isoformat()), "Volgeboekt")
        # Expliciet veld, zodat de kalender niet op de reden-tekst hoeft te matchen.
        vol = {d["date"]: d.get("vol") for d in data["closed_dates"]}
        self.assertIs(vol.get(target.isoformat()), True)

    def test_date_with_room_stays_available(self) -> None:
        available = self._config()["available_dates"]
        target = date.fromisoformat(available[0]["date"])
        weekday = target.isoweekday()
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=weekday,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )
        # Slechts 1 order: nog ruimte -> dag blijft beschikbaar.
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=target,
            pickup_location=self.location,
            pickup_time_start=time(9, 0),
        )
        data = self._config()
        avail_dates = {d["date"] for d in data["available_dates"]}
        self.assertIn(target.isoformat(), avail_dates)
        self.assertFalse(any(d.get("vol") for d in data["closed_dates"]))
