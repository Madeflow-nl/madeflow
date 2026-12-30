"""Service-test voor de bon-enqueue-helper (C7c).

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


class EnqueueReceiptTests(MadeFlowTestCase):
    """`enqueue_receipt` zet de bon na commit in de queue; True = geaccepteerd."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Shop", address="X 1"
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="pin",
            order_date=timezone.now(),
            total=Decimal("10.50"),
            pickup_date=timezone.localdate() + timedelta(days=1),
            pickup_location=self.location,
        )

    @patch("notifications.email_queue.enqueue.enqueue")
    def test_enqueues_with_receipt_key_and_returns_true(self, mock_enqueue: MagicMock) -> None:
        from orders.services.receipt import enqueue_receipt

        with self.captureOnCommitCallbacks(execute=True):
            accepted = enqueue_receipt(self.order, "klant@example.com")

        self.assertTrue(accepted)
        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "kassa_receipt")
        self.assertEqual(kwargs["recipient"], "klant@example.com")
        self.assertEqual(kwargs["context_ids"], {"order_id": self.order.id})
        self.assertEqual(kwargs["idempotency_key"], f"receipt:{self.order.id}")

    @patch("notifications.email_queue.enqueue.enqueue")
    def test_no_email_returns_false_and_skips(self, mock_enqueue: MagicMock) -> None:
        from orders.services.receipt import enqueue_receipt

        with self.captureOnCommitCallbacks(execute=True):
            accepted = enqueue_receipt(self.order, "")

        self.assertFalse(accepted)
        mock_enqueue.assert_not_called()


class ReceiptPaymentLabelTests(MadeFlowTestCase):
    """`build_receipt_context` toont een nette naam per betaalmethode.

    Zonder eigen label viel de bon terug op de ruwe code, dus "Betaald · bitcoin"
    in plaats van "Betaald · Bitcoin".
    """

    def _label(self, payment_method: str) -> str:
        from orders.services.receipt import build_receipt_context

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method=payment_method,
            order_date=timezone.now(),
            total=Decimal("10.50"),
        )
        label: str = build_receipt_context(order)["payment_label"]
        return label

    def test_bitcoin_krijgt_nette_naam(self) -> None:
        self.assertEqual(self._label("bitcoin"), "Bitcoin")

    def test_bestaande_labels_ongewijzigd(self) -> None:
        self.assertEqual(self._label("contant"), "Contant")
        self.assertEqual(self._label("pin"), "Pin")
        self.assertEqual(self._label("mollie"), "Online")
        self.assertEqual(self._label("cod"), "Bij afhalen")
