"""Endpoint-tests voor POST /orders/<order_id>/resend-email/ (Laag 2)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from notifications.models import EmailDeliveryLog
from orders.models import Order
from orders.models.location import PickupLocation


class ResendOrderEmailEndpointTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
        )
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            order_id=self.order.id,
            email_type="order_confirmation",
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="mg.example.com",
            mailgun_event_id="evt-ep-1",
        )

    def _url(self, order_id: int) -> str:
        return reverse("orders:api_resend_email", args=[order_id])

    def _post(self, order_id: int, payload: dict[str, str]) -> int:
        resp = self.client.post(
            self._url(order_id),
            data=json.dumps(payload),
            content_type="application/json",
        )
        return resp.status_code

    @patch("notifications.services.send_payment_reminder", return_value=True)
    def test_happy_post_200(self, mock_send: MagicMock) -> None:
        # payment_reminder is resendbaar maar (nog) niet geregistreerd -> directe weg.
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            order_id=self.order.id,
            email_type="payment_reminder",
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="mg.example.com",
            mailgun_event_id="evt-ep-pr",
        )
        resp = self.client.post(
            self._url(self.order.pk),
            data=json.dumps({"email_type": "payment_reminder"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["email_type"], "payment_reminder")
        self.assertEqual(body["via"], "direct")
        mock_send.assert_called_once()

    @patch("notifications.services.resend.enqueue")
    def test_registered_type_returns_via_queue(self, mock_enqueue: MagicMock) -> None:
        """Geregistreerd type -> 200 met via='queue' (stuurt de toast-copy)."""
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            order_id=self.order.id,
            email_type="ready_for_pickup",
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="mg.example.com",
            mailgun_event_id="evt-ep-rfp",
        )
        resp = self.client.post(
            self._url(self.order.pk),
            data=json.dumps({"email_type": "ready_for_pickup"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["via"], "queue")
        mock_enqueue.assert_called_once()

    @patch("notifications.services.send_order_confirmation", return_value=True)
    def test_other_tenant_order_404(self, mock_send: MagicMock) -> None:
        """Order van een andere tenant -> 404 via for_tenant-filter, geen send."""
        other_tenant = Tenant.objects.create(
            name="OtherBakery", slug="otherbakery", domain="otherbakery.example.com"
        )
        other_customer = Customer.objects.create(
            tenant=other_tenant,
            email="ander@example.com",
            price_category=self.price_category,
        )
        other_location = PickupLocation.objects.create(
            tenant=other_tenant, name="Andere Winkel", type="shop", is_active=True
        )
        other_order = Order.objects.create(
            tenant=other_tenant,
            customer=other_customer,
            pickup_date=date.today(),
            pickup_location=other_location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        EmailDeliveryLog.objects.create(
            tenant=other_tenant,
            order_id=other_order.id,
            email_type="order_confirmation",
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="ander@example.com",
            sender_domain="mg.example.com",
            mailgun_event_id="evt-ep-other",
        )

        status_code = self._post(other_order.pk, {"email_type": "order_confirmation"})
        self.assertEqual(status_code, 404)
        mock_send.assert_not_called()

    @patch("notifications.services.send_order_confirmation", return_value=True)
    def test_low_role_403(self, mock_send: MagicMock) -> None:
        """Gebruiker met te lage rol (cashier) krijgt 403, geen verzending."""
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_CASHIER
        )

        status_code = self._post(self.order.pk, {"email_type": "order_confirmation"})
        self.assertEqual(status_code, 403)
        mock_send.assert_not_called()

    @patch("notifications.services.send_order_confirmation", return_value=True)
    def test_bad_email_type_400(self, mock_send: MagicMock) -> None:
        """Ongeldig email_type -> 400 via ChoiceField, geen verzending."""
        status_code = self._post(self.order.pk, {"email_type": "bakery_new_order"})
        self.assertEqual(status_code, 400)
        mock_send.assert_not_called()

    @patch("notifications.services.send_order_confirmation", return_value=True)
    def test_resendable_type_without_prior_log_400(self, mock_send: MagicMock) -> None:
        """Resendable type maar geen eerdere log voor deze order -> 400."""
        status_code = self._post(self.order.pk, {"email_type": "ready_for_pickup"})
        self.assertEqual(status_code, 400)
        mock_send.assert_not_called()
