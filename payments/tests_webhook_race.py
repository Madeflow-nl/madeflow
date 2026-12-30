"""Tests for atomic webhook processing and race condition prevention."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation
from payments.models import Payment
from payments.services import PaymentService


@override_settings(MOLLIE_API_KEY="test_mock_key")
class WebhookRaceConditionTest(TestCase):
    """Tests that concurrent webhook calls are handled atomically."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.customer = Customer.objects.create(
            name="Test Klant",
            email="race@example.com",
            tenant=self.tenant,
        )
        self.location = PickupLocation.objects.create(
            name="Test Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="pending",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.payment = Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_race_001",
            status="pending",
            amount=Decimal("25.00"),
        )

    def _make_mollie_mock(self) -> MagicMock:
        """Create a mock Mollie payment response with status 'paid'."""
        mollie_payment = MagicMock()
        mollie_payment.status = "paid"
        mollie_payment.id = "tr_race_001"
        mollie_payment.method = "ideal"
        mollie_payment.paid_at = "2026-03-01T12:00:00+00:00"
        return mollie_payment

    @patch("payments.services.MollieClient")
    def test_concurrent_webhook_idempotent(self, mock_client_cls: MagicMock) -> None:
        """Two webhook calls for the same payment result in only one order transition."""
        mollie_mock = self._make_mollie_mock()
        mock_client = MagicMock()
        mock_client.payments.get.return_value = mollie_mock
        mock_client_cls.return_value = mock_client

        service = PaymentService(tenant=self.tenant)

        with patch("payments.services.OrderStatusService") as mock_status_service_cls:
            mock_status_service = MagicMock()
            mock_status_service_cls.return_value = mock_status_service

            # First call: should transition order to "processing"
            service.process_webhook("tr_race_001")

            # Second call: payment is now "paid" (terminal), should be idempotent
            service.process_webhook("tr_race_001")

            # transition() should only be called once
            self.assertEqual(mock_status_service.transition.call_count, 1)

        # Verify payment is in terminal state
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")

    @patch("payments.services.MollieClient")
    def test_webhook_atomic_payment_and_order(self, mock_client_cls: MagicMock) -> None:
        """If order transition fails, payment status is not updated (atomic rollback)."""
        mollie_mock = self._make_mollie_mock()
        mock_client = MagicMock()
        mock_client.payments.get.return_value = mollie_mock
        mock_client_cls.return_value = mock_client

        service = PaymentService(tenant=self.tenant)

        with patch("payments.services.OrderStatusService") as mock_status_service_cls:
            mock_status_service = MagicMock()
            mock_status_service.transition.side_effect = RuntimeError("Unexpected DB error")
            mock_status_service_cls.return_value = mock_status_service

            with self.assertRaises(RuntimeError):
                service.process_webhook("tr_race_001")

        # Payment status should still be "pending" because the transaction rolled back
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")
