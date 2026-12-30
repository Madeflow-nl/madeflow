"""Service-test voor de orderbevestiging-enqueue-helper (C7a).

`enqueue_order_confirmation` stuurt de creatie-bevestiging via de email-queue.
Renderer-inhoud wordt apart gedekt in
notifications/tests_order_confirmation_queue.py.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation


class OrderConfirmationEnqueueTests(MadeFlowTestCase):
    """De enqueue-helper zet de bevestiging na commit in de queue."""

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
            pickup_date=timezone.localdate() + timedelta(days=5),
            pickup_location=self.location,
        )

    @patch("orders.services._order_confirmation_email.enqueue")
    def test_enqueues_with_stable_key_after_commit(self, mock_enqueue: MagicMock) -> None:
        from orders.services._order_confirmation_email import enqueue_order_confirmation

        with self.captureOnCommitCallbacks(execute=True):
            enqueue_order_confirmation(self.order)

        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["tenant_id"], self.tenant.id)
        self.assertEqual(kwargs["mail_type"], "order_confirmation")
        self.assertEqual(kwargs["recipient"], "klant@example.com")
        self.assertEqual(kwargs["context_ids"], {"order_id": self.order.id})
        self.assertEqual(kwargs["idempotency_key"], f"order-confirmation:{self.order.id}")

    @patch("orders.services._order_confirmation_email.enqueue")
    def test_no_recipient_skips_enqueue(self, mock_enqueue: MagicMock) -> None:
        from orders.services._order_confirmation_email import enqueue_order_confirmation

        self.customer.email = ""
        self.customer.save(update_fields=["email"])

        with self.captureOnCommitCallbacks(execute=True):
            enqueue_order_confirmation(self.order)

        mock_enqueue.assert_not_called()

    @patch("orders.services._order_confirmation_email.enqueue")
    def test_on_account_enqueues_with_account_key(self, mock_enqueue: MagicMock) -> None:
        from orders.services._order_confirmation_email import (
            enqueue_order_confirmation_on_account,
        )

        with self.captureOnCommitCallbacks(execute=True):
            enqueue_order_confirmation_on_account(self.order)

        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "order_confirmation_on_account")
        self.assertEqual(kwargs["recipient"], "klant@example.com")
        self.assertEqual(kwargs["context_ids"], {"order_id": self.order.id})
        self.assertEqual(kwargs["idempotency_key"], f"order-confirmation-account:{self.order.id}")

    def test_klantmail_carries_the_order_language_context(self) -> None:
        # COMMIT_74: de context hoort bij dit event en deze ontvanger, in de ordertaal.
        from django.test import override_settings

        from orders.services._order_confirmation_email import enqueue_klantmail

        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.order.language = "de"
        self.order.save(update_fields=["language"])
        send = MagicMock()
        with override_settings(MAIL_CONTEXT_EMISSION=True):
            enqueue_klantmail(self.order, "order_shipped", "klant@example.com", "k:1", send)
        context = send.call_args.kwargs["communication_context"]
        self.assertEqual((context.event_key, context.language), ("k:1", "de"))
        self.assertEqual(send.call_args.kwargs["context_ids"], {"order_id": self.order.id})
