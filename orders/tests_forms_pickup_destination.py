"""Deuren voor de gezamenlijke afhaalwijziging."""

from __future__ import annotations

from datetime import date, time
from unittest.mock import patch

from django.contrib.messages import get_messages
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from orders import tests_services_order_pickup_edit as fixtures
from orders.api.order_edit_serializers import LocationUpdateSerializer, PickupDateUpdateSerializer
from orders.forms import OrderDetailEditForm


class PickupDestinationDoorTests(fixtures.PickupDestinationTests):
    def test_valid_with_date_and_location(self) -> None:
        """Beide velden ingevuld."""
        from orders.models import PickupLocation

        location = PickupLocation.objects.create(tenant=self.tenant, name="Testwinkel")
        data = {"pickup_date": "2026-04-20", "pickup_location": str(location.pk)}
        form = OrderDetailEditForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["pickup_date"], date(2026, 4, 20))
        self.assertEqual(form.cleaned_data["pickup_location"], location.pk)

    def test_delivery_form_does_not_validate_retained_pickup_location_against_delivery_date(
        self,
    ) -> None:
        self.order.fulfilment_type = "delivery"
        self.order.delivery_date = self.day
        self.location.open_days = [1]
        self.location.save(update_fields=["open_days"])
        form = OrderDetailEditForm(
            {"pickup_date": "2026-05-19"}, tenant=self.tenant, order=self.order
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_missing_time_field_keeps_time_and_checks_full_target(self) -> None:
        self._occupy(move_date=True)
        form = OrderDetailEditForm(
            {"pickup_date": self.target_day.isoformat()}, tenant=self.tenant, order=self.order
        )
        self.assertFalse(form.is_valid())
        self.assertIn("pickup_time_start", form.errors)

    def test_explicit_empty_time_and_unchanged_order_are_valid(self) -> None:
        self._occupy(move_date=True)
        for data in (
            {"pickup_date": self.target_day.isoformat(), "pickup_time_start": ""},
            {"pickup_date": self.day.isoformat(), "pickup_time_start": "10:00"},
        ):
            form = OrderDetailEditForm(data, tenant=self.tenant, order=self.order)
            self.assertTrue(form.is_valid(), form.errors)

    def test_customer_serializers_reject_full_destination(self) -> None:
        self._occupy(move_date=True)
        self._occupy(move_date=False)
        for cls, data in (
            (PickupDateUpdateSerializer, {"pickup_date": self.target_day.isoformat()}),
            (LocationUpdateSerializer, {"pickup_location_id": self.target_location.pk}),
        ):
            serializer = cls(data=data, context={"order": self.order, "tenant": self.tenant})
            self.assertFalse(serializer.is_valid())
            self.assertIn("vol", str(serializer.errors))

    def test_api_service_race_returns_conflict_for_date_and_location(self) -> None:
        CustomerAccount.objects.create(tenant=self.tenant, customer=self.customer, user=self.user)
        client = APIClient()
        client.force_authenticate(self.user)
        for action, data, service in (
            (
                "update-pickup-date",
                {"pickup_date": self.target_day.isoformat()},
                "update_pickup_date",
            ),
            (
                "update-location",
                {"pickup_location_id": self.target_location.pk},
                "update_pickup_location",
            ),
        ):
            with patch(
                f"orders.api.order_edit_views.{service}",
                side_effect=ValueError("Doelblok is verdwenen."),
            ):
                response = client.post(
                    reverse(f"api:order-edit-{action}", args=[self.order.pk]), data, format="json"
                )
            self.assertEqual(response.status_code, 409, response.data)

    def test_backoffice_saves_only_final_destination_and_reports_location_mail(self) -> None:
        self._occupy(move_date=True)
        with patch("orders.views.order_detail.date", wraps=date) as clock:
            clock.today.return_value = date(2026, 5, 6)
            with patch("notifications.services.send_pickup_location_changed") as send:
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.post(
                        reverse("orders:detail", args=[self.order.pk]),
                        {
                            "pickup_date": self.target_day.isoformat(),
                            "pickup_location": self.target_location.pk,
                            "pickup_time_start": "10:00",
                            "notify_customer": "false",
                        },
                    )
                send.assert_called_once()
        self.assertEqual(response.status_code, 302)
        self.order.refresh_from_db()
        self.assertEqual(
            (self.order.pickup_date, self.order.pickup_location, self.order.pickup_time_start),
            (self.target_day, self.target_location, time(10)),
        )
        messages = [str(message) for message in get_messages(response.wsgi_request)]
        self.assertTrue(any("nieuwe afhaallocatie" in message for message in messages), messages)
