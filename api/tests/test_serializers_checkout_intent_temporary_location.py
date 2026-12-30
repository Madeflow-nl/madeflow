"""Checkout-buitendeur: geen herhaalwens op een tijdelijke afhaallocatie."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from api.tests._base import OrderCreateEndpointTestBase
from orders.models import Order
from recurring_orders.services.temporary_location import TEMPORARY_LOCATION_MESSAGE


class CheckoutRecurringTemporaryLocationTests(OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        super().setUp()
        user = User.objects.create_user(username="markt@example.com")
        CustomerAccount.objects.create(
            user=user, customer=self.existing_customer, tenant=self.tenant, allows_on_account=True
        )
        self.client.force_authenticate(user=user)  # type: ignore[attr-defined]
        turnstile = patch("api.views.webshop_order.verify_turnstile", return_value=True)
        turnstile.start()
        self.addCleanup(turnstile.stop)

    def _data(self) -> dict[str, object]:
        data = self._pickup_order_data()
        pickup_date = date.fromisoformat(str(data["pickup_date"]))
        data["idempotency_key"] = str(uuid4())
        data["recurring_intent"] = {
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": (pickup_date + timedelta(days=7)).isoformat(),
            "payment_method": "",
        }
        return data

    def test_herhaalwens_op_tijdelijke_locatie_geeft_400(self) -> None:
        data = self._data()
        self.location.available_until = date.fromisoformat(str(data["pickup_date"]))
        self.location.save(update_fields=["available_until"])

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn(TEMPORARY_LOCATION_MESSAGE, str(response.json()))
        self.assertEqual(Order.objects.count(), 0)

    def test_eenmalig_op_tijdelijke_locatie_mag(self) -> None:
        self.client.force_authenticate(user=None)  # type: ignore[attr-defined]
        data = self._pickup_order_data()
        self.location.available_until = date.fromisoformat(str(data["pickup_date"]))
        self.location.save(update_fields=["available_until"])

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201, response.json())
