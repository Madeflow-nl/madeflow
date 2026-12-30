"""Tests voor de resend-service (Laag 2, MadeFlowTestCase)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from notifications.models import EmailDeliveryLog
from notifications.services.resend import (
    RESENDABLE_EMAIL_TYPES,
    ReactivateNotAllowed,
    ResendNotAllowed,
    reactivate_customer_email,
    resend_order_email,
)
from orders.models import Order
from orders.models.location import PickupLocation


class ResendOrderEmailServiceTests(MadeFlowTestCase):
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
        # Eerdere log van een niet-geregistreerd type (payment_reminder blijft de
        # directe send) -> logbron-check slaagt voor de directe-pad-tests. Een
        # geregistreerd type (order_confirmation/ready_for_pickup) gaat via de
        # queue; dat dekken de queue-pad-tests apart.
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            order_id=self.order.id,
            email_type="payment_reminder",
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="mg.example.com",
            mailgun_event_id="evt-resend-svc-1",
        )

    @patch("notifications.services.send_payment_reminder", return_value=True)
    def test_resend_calls_send_func_and_logs_activity(self, mock_send: MagicMock) -> None:
        ok = resend_order_email(self.order, "payment_reminder", actor=self.user)
        self.assertTrue(ok)
        mock_send.assert_called_once_with(self.order)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="order_email_resent",
                target_type="order",
                target_id=self.order.id,
            ).exists()
        )

    @patch("notifications.services.send_payment_reminder", return_value=False)
    def test_resend_no_activity_log_when_send_returns_false(self, mock_send: MagicMock) -> None:
        """Bij een gefaalde verzending wordt GEEN activity-log geschreven."""
        ok = resend_order_email(self.order, "payment_reminder", actor=self.user)
        self.assertFalse(ok)
        self.assertFalse(
            ActivityLog.objects.filter(tenant=self.tenant, action="order_email_resent").exists()
        )

    def test_resend_rejects_non_resendable_type(self) -> None:
        """Type buiten RESENDABLE_EMAIL_TYPES -> ResendNotAllowed (fail-closed)."""
        with self.assertRaises(ResendNotAllowed):
            resend_order_email(self.order, "bakery_new_order", actor=self.user)

    def test_resend_rejects_resendable_type_without_prior_log(self) -> None:
        """Type IS resendable, maar er bestaat geen eerdere log: fail-closed."""
        self.assertIn("ready_for_pickup", RESENDABLE_EMAIL_TYPES)
        with self.assertRaises(ResendNotAllowed):
            resend_order_email(self.order, "ready_for_pickup", actor=self.user)

    @patch("notifications.services.resend.enqueue")
    def test_registered_type_resends_via_queue(self, mock_enqueue: MagicMock) -> None:
        """Geregistreerd type (ready_for_pickup) -> queue met verse key + via=queue."""
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            order_id=self.order.id,
            email_type="ready_for_pickup",
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="mg.example.com",
            mailgun_event_id="evt-resend-svc-rfp",
        )

        ok = resend_order_email(self.order, "ready_for_pickup", actor=self.user)

        self.assertTrue(ok)
        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["tenant_id"], self.tenant.id)
        self.assertEqual(kwargs["mail_type"], "ready_for_pickup")
        self.assertEqual(kwargs["recipient"], "klant@example.com")
        self.assertEqual(kwargs["context_ids"], {"order_id": self.order.id})
        self.assertTrue(
            kwargs["idempotency_key"].startswith(f"resend:ready_for_pickup:{self.order.id}:")
        )
        log = ActivityLog.objects.get(tenant=self.tenant, action="order_email_resent")
        self.assertEqual(log.changes.get("via"), "queue")

    @patch("notifications.services.resend.enqueue")
    @patch("notifications.services.send_payment_reminder", return_value=True)
    def test_unregistered_type_stays_direct(
        self, mock_send: MagicMock, mock_enqueue: MagicMock
    ) -> None:
        """Type zonder renderer (payment_reminder) blijft de directe send."""
        ok = resend_order_email(self.order, "payment_reminder", actor=self.user)

        self.assertTrue(ok)
        mock_send.assert_called_once_with(self.order)
        mock_enqueue.assert_not_called()


class ReactivateCustomerEmailServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.email_invalid = True
        self.customer.email_invalid_reason = "Het e-mailadres bestaat niet of is ongeldig."
        self.customer.email_invalid_at = timezone.now()
        self.customer.save()

    @patch("notifications.services.resend.remove_from_suppression_list", return_value=True)
    def test_reactivate_resets_flag_and_logs_activity(self, mock_remove: MagicMock) -> None:
        ok = reactivate_customer_email(self.customer, actor=self.user)
        self.assertTrue(ok)
        mock_remove.assert_called_once_with(self.tenant, "klant@example.com")

        self.customer.refresh_from_db()
        self.assertFalse(self.customer.email_invalid)
        self.assertEqual(self.customer.email_invalid_reason, "")
        self.assertIsNone(self.customer.email_invalid_at)

        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="customer_email_reactivated",
                target_type="customer",
                target_id=self.customer.id,
            ).exists()
        )

    @patch("notifications.services.resend.remove_from_suppression_list", return_value=False)
    def test_reactivate_fail_closed_when_suppression_fails(self, mock_remove: MagicMock) -> None:
        """Fail-closed: bij suppression-verwijdering=False blijft de flag staan."""
        ok = reactivate_customer_email(self.customer, actor=self.user)
        self.assertFalse(ok)

        self.customer.refresh_from_db()
        self.assertTrue(self.customer.email_invalid)
        self.assertNotEqual(self.customer.email_invalid_reason, "")
        self.assertIsNotNone(self.customer.email_invalid_at)

        self.assertFalse(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="customer_email_reactivated"
            ).exists()
        )

    def test_reactivate_rejects_customer_without_email(self) -> None:
        """Geen e-mail = niets om uit suppression te verwijderen, niets om te resetten."""
        self.customer.email = ""
        self.customer.save()
        with self.assertRaises(ReactivateNotAllowed):
            reactivate_customer_email(self.customer, actor=self.user)
