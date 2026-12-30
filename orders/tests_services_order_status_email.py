"""Service-tests voor de status-mail enqueue-helpers (C7b).

Renderer-inhoud wordt apart gedekt in
notifications/tests_order_status_renderers.py.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation


class StatusEmailEnqueueTests(MadeFlowTestCase):
    """De status-enqueue-helpers zetten hun mail na commit in de queue."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Shop", address="X 1"
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.50"),
            pickup_date=timezone.localdate() + timedelta(days=2),
            pickup_location=self.location,
        )

    @patch("orders.services._order_status_email.enqueue")
    def test_payment_failed_enqueues_with_key(self, mock_enqueue: MagicMock) -> None:
        from orders.services._order_status_email import enqueue_payment_failed

        with self.captureOnCommitCallbacks(execute=True):
            enqueue_payment_failed(self.order)

        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "payment_failed")
        self.assertEqual(kwargs["recipient"], "klant@example.com")
        self.assertEqual(kwargs["context_ids"], {"order_id": self.order.id})
        self.assertEqual(kwargs["idempotency_key"], f"payment-failed:{self.order.id}")

    @patch("orders.services._order_status_email.enqueue")
    def test_payment_failed_no_recipient_skips(self, mock_enqueue: MagicMock) -> None:
        from orders.services._order_status_email import enqueue_payment_failed

        self.customer.email = ""
        self.customer.save(update_fields=["email"])

        with self.captureOnCommitCallbacks(execute=True):
            enqueue_payment_failed(self.order)

        mock_enqueue.assert_not_called()

    @patch("orders.services._order_status_email.enqueue")
    def test_order_shipped_enqueues_with_key(self, mock_enqueue: MagicMock) -> None:
        from orders.services._order_status_email import enqueue_order_shipped

        with self.captureOnCommitCallbacks(execute=True):
            enqueue_order_shipped(self.order)

        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "order_shipped")
        self.assertEqual(kwargs["recipient"], "klant@example.com")
        self.assertEqual(kwargs["context_ids"], {"order_id": self.order.id})
        self.assertEqual(kwargs["idempotency_key"], f"order-shipped:{self.order.id}")

    @patch("orders.services._order_status_email.enqueue")
    def test_order_cancelled_enqueues_with_key(self, mock_enqueue: MagicMock) -> None:
        from orders.services._order_status_email import enqueue_order_cancelled

        with self.captureOnCommitCallbacks(execute=True):
            enqueue_order_cancelled(self.order)

        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "order_cancelled")
        self.assertEqual(kwargs["recipient"], "klant@example.com")
        self.assertEqual(kwargs["context_ids"], {"order_id": self.order.id})
        self.assertEqual(kwargs["idempotency_key"], f"order-cancelled:{self.order.id}")

    @patch("orders.services._order_status_email.enqueue")
    def test_new_order_notification_enqueues_to_baker(self, mock_enqueue: MagicMock) -> None:
        from orders.services._order_status_email import enqueue_new_order_notification

        self.tenant.notification_email = "bakker@example.com"
        self.tenant.notification_preference = "both"
        self.tenant.save(update_fields=["notification_email", "notification_preference"])

        with self.captureOnCommitCallbacks(execute=True):
            enqueue_new_order_notification(self.order)

        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "bakery_new_order")
        self.assertEqual(kwargs["recipient"], "bakker@example.com")
        self.assertEqual(kwargs["context_ids"], {"order_id": self.order.id})
        self.assertEqual(kwargs["idempotency_key"], f"new-order-baker:{self.order.id}")

    @patch("orders.services._order_status_email.enqueue")
    def test_new_order_notification_skips_when_preference_inbox(
        self, mock_enqueue: MagicMock
    ) -> None:
        from orders.services._order_status_email import enqueue_new_order_notification

        self.tenant.notification_email = "bakker@example.com"
        self.tenant.notification_preference = "inbox"
        self.tenant.save(update_fields=["notification_email", "notification_preference"])

        with self.captureOnCommitCallbacks(execute=True):
            enqueue_new_order_notification(self.order)

        mock_enqueue.assert_not_called()
