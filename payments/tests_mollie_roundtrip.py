"""Mollie payment round-trip test: create → webhook → status update."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from payments.models import Payment
from payments.services import PaymentService


@override_settings(ALLOWED_HOSTS=["*"])
class MolliePaymentRoundtripTests(MadeFlowTestCase):
    """Full payment lifecycle: create payment → webhook → order status."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mollie_key"
        self.tenant.save(update_fields=["mollie_api_key"])

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="PAY-001",
            order_date=timezone.now(),
            total=Decimal("25.00"),
            total_tax=Decimal("2.25"),
            status="pending",
            payment_method="mollie",
        )

    @patch("payments.services.MollieClient")
    def test_create_payment_stores_mollie_id(self, mock_client_cls: MagicMock) -> None:
        """create_payment creates Payment record with mollie_payment_id."""
        mock_mollie = MagicMock()
        mock_mollie.payments.create.return_value = MagicMock(
            id="tr_test123",
            checkout_url="https://checkout.mollie.com/test",
        )
        mock_client_cls.return_value = mock_mollie

        service = PaymentService(tenant=self.tenant)
        payment, checkout_url = service.create_payment(
            order=self.order,
            redirect_url="https://example.com/return/",
            webhook_url="https://example.com/webhook/",
        )

        self.assertEqual(payment.mollie_payment_id, "tr_test123")
        self.assertEqual(checkout_url, "https://checkout.mollie.com/test")
        self.assertEqual(payment.status, "pending")
        self.assertEqual(payment.order, self.order)

    @patch("payments.services.MollieClient")
    def test_webhook_paid_transitions_order(self, mock_client_cls: MagicMock) -> None:
        """Webhook with paid status transitions order to processing."""
        # Create a pending payment
        payment = Payment.objects.create(
            order=self.order,
            amount=self.order.total,
            status="pending",
            mollie_payment_id="tr_webhook_test",
        )

        # Mock Mollie API verification
        mock_mollie = MagicMock()
        mock_payment = MagicMock()
        mock_payment.status = "paid"
        mock_payment.id = "tr_webhook_test"
        mock_payment.method = "ideal"
        mock_payment.paid_at = "2026-03-29T10:00:00+00:00"
        mock_mollie.payments.get.return_value = mock_payment
        mock_client_cls.return_value = mock_mollie

        service = PaymentService(tenant=self.tenant)
        result = service.process_webhook("tr_webhook_test")

        self.assertEqual(result.status, "paid")
        self.assertEqual(result.method, "ideal")
        self.assertIsNotNone(result.paid_at)

        # Order should be transitioned to processing
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")

    @patch("payments.services.MollieClient")
    def test_webhook_failed_transitions_order(self, mock_client_cls: MagicMock) -> None:
        """Webhook with failed status transitions order to failed."""
        Payment.objects.create(
            order=self.order,
            amount=self.order.total,
            status="pending",
            mollie_payment_id="tr_failed_test",
        )

        mock_mollie = MagicMock()
        mock_payment = MagicMock()
        mock_payment.status = "failed"
        mock_payment.id = "tr_failed_test"
        mock_payment.method = None
        mock_payment.paid_at = None
        mock_mollie.payments.get.return_value = mock_payment
        mock_client_cls.return_value = mock_mollie

        service = PaymentService(tenant=self.tenant)
        result = service.process_webhook("tr_failed_test")

        self.assertEqual(result.status, "failed")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "failed")

    @patch("payments.services.MollieClient")
    def test_webhook_idempotent_for_terminal_status(self, mock_client_cls: MagicMock) -> None:
        """Webhook for already-paid payment does not change status."""
        payment = Payment.objects.create(
            order=self.order,
            amount=self.order.total,
            status="paid",
            mollie_payment_id="tr_idempotent",
        )

        mock_mollie = MagicMock()
        mock_payment = MagicMock()
        mock_payment.status = "paid"
        mock_payment.id = "tr_idempotent"
        mock_payment.method = "ideal"
        mock_payment.paid_at = "2026-03-29T10:00:00+00:00"
        mock_mollie.payments.get.return_value = mock_payment
        mock_client_cls.return_value = mock_mollie

        service = PaymentService(tenant=self.tenant)
        result = service.process_webhook("tr_idempotent")

        # Status unchanged
        self.assertEqual(result.status, "paid")

    @patch("payments.services.MollieClient")
    def test_webhook_view_returns_200(self, mock_client_cls: MagicMock) -> None:
        """POST /api/payments/webhook/ always returns 200."""
        Payment.objects.create(
            order=self.order,
            amount=self.order.total,
            status="pending",
            mollie_payment_id="tr_view_test",
        )

        mock_mollie = MagicMock()
        mock_payment = MagicMock()
        mock_payment.status = "paid"
        mock_payment.id = "tr_view_test"
        mock_payment.method = "ideal"
        mock_payment.paid_at = "2026-03-29T10:00:00+00:00"
        mock_mollie.payments.get.return_value = mock_payment
        mock_client_cls.return_value = mock_mollie

        resp = self.client.post(
            "/api/payments/webhook/",
            data={"id": "tr_view_test"},
        )
        self.assertEqual(resp.status_code, 200)

    def test_webhook_view_unknown_id_returns_200(self) -> None:
        """Webhook with unknown payment ID still returns 200 (no Mollie retries)."""
        resp = self.client.post(
            "/api/payments/webhook/",
            data={"id": "tr_nonexistent"},
        )
        self.assertEqual(resp.status_code, 200)

    def test_webhook_view_empty_id_returns_200(self) -> None:
        """Webhook without payment ID returns 200."""
        resp = self.client.post("/api/payments/webhook/", data={})
        self.assertEqual(resp.status_code, 200)
