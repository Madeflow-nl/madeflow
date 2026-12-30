"""Tests voor pickup_time_start-validatie in OrderCreateSerializer (via endpoint)."""

from __future__ import annotations

from datetime import date, time, timedelta
from unittest.mock import MagicMock, patch

from api.tests._base import OrderCreateEndpointTestBase
from orders.models import PickupSlot


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class OrderCreateSlotValidationTests(OrderCreateEndpointTestBase):
    """Cross-field: een gekozen tijdsblok moet bestaan voor (locatie, weekdag)."""

    def setUp(self) -> None:
        super().setUp()
        self.pickup_dt = date.today() + timedelta(days=7)
        self.slot = PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=self.pickup_dt.isoweekday(),
            start_time=time(10, 0),
            end_time=time(11, 0),
        )

    def test_valid_slot_accepted(self, _mock: MagicMock) -> None:
        data = self._pickup_order_data()
        data["pickup_date"] = self.pickup_dt.isoformat()
        data["pickup_time_start"] = "10:00"
        resp = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(resp.status_code, 201)

    def test_null_slot_accepted(self, _mock: MagicMock) -> None:
        data = self._pickup_order_data()
        data["pickup_date"] = self.pickup_dt.isoformat()
        # geen pickup_time_start = "geen voorkeur"
        resp = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(resp.status_code, 201)

    def test_nonexistent_slot_rejected(self, _mock: MagicMock) -> None:
        data = self._pickup_order_data()
        data["pickup_date"] = self.pickup_dt.isoformat()
        data["pickup_time_start"] = "14:00"  # geen slot om 14:00
        resp = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("pickup_time_start", resp.json())

    def test_delivery_with_slot_rejected(self, _mock: MagicMock) -> None:
        data = self._delivery_order_data()
        data["pickup_time_start"] = "10:00"
        resp = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("pickup_time_start", resp.json())
