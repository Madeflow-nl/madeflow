"""Tests voor de fail-closed EUR 0-guard in ``create_payment``.

PLAN_NULEURO_ORDER_HARDENING COMMIT_2: geen enkele callsite mag nog een
onbetaalbare EUR 0-Mollie-betaling aanmaken. ``create_payment`` raist bij een
af te rekenen bedrag van EUR 0 (of minder), roept Mollie niet aan en laat geen
Payment-rij achter. Betaalde flows (EUR > 0) blijven ongewijzigd.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from payments.models import Payment
from payments.services import PaymentService


class CreatePaymentZeroAmountGuardTests(MadeFlowTestCase):
    """De fail-closed raise bij ``charge <= 0``."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mollie_key"
        self.tenant.save(update_fields=["mollie_api_key"])

    def _order(self, total: Decimal) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="PAY-EUR0",
            order_date=timezone.now(),
            total=total,
            status="pending",
            payment_method="mollie",
        )

    @patch("payments.services.MollieClient")
    def test_zero_order_raises_without_mollie_or_payment_row(
        self, mock_client_cls: MagicMock
    ) -> None:
        """EUR 0-order: raise, geen Mollie-call, geen achtergebleven Payment-rij."""
        mock_mollie = MagicMock()
        mock_client_cls.return_value = mock_mollie
        order = self._order(Decimal("0.00"))

        service = PaymentService(tenant=self.tenant)
        with self.assertRaises(ValueError) as ctx:
            service.create_payment(
                order=order,
                redirect_url="https://example.com/return/",
                webhook_url="https://example.com/webhook/",
            )

        self.assertIn("EUR 0", str(ctx.exception))
        mock_mollie.payments.create.assert_not_called()
        self.assertEqual(Payment.objects.filter(order=order).count(), 0)

    @patch("payments.services.MollieClient")
    def test_zero_amount_override_on_positive_order_raises(
        self, mock_client_cls: MagicMock
    ) -> None:
        """EUR 0-delta (amount=0) op een order > 0 raist ook: guard op charge."""
        mock_mollie = MagicMock()
        mock_client_cls.return_value = mock_mollie
        order = self._order(Decimal("25.00"))

        service = PaymentService(tenant=self.tenant)
        with self.assertRaises(ValueError):
            service.create_payment(
                order=order,
                redirect_url="https://example.com/return/",
                webhook_url="https://example.com/webhook/",
                amount=Decimal("0.00"),
            )

        mock_mollie.payments.create.assert_not_called()
        self.assertEqual(Payment.objects.filter(order=order).count(), 0)

    @patch("payments.services.MollieClient")
    def test_positive_order_still_creates_payment_and_calls_mollie(
        self, mock_client_cls: MagicMock
    ) -> None:
        """EUR > 0 ongewijzigd: maakt Payment-rij en roept Mollie aan."""
        mock_mollie = MagicMock()
        mock_mollie.payments.create.return_value = MagicMock(
            id="tr_eur0_ok",
            checkout_url="https://checkout.mollie.com/test",
        )
        mock_client_cls.return_value = mock_mollie
        order = self._order(Decimal("25.00"))

        service = PaymentService(tenant=self.tenant)
        payment, checkout_url = service.create_payment(
            order=order,
            redirect_url="https://example.com/return/",
            webhook_url="https://example.com/webhook/",
        )

        mock_mollie.payments.create.assert_called_once()
        self.assertEqual(payment.mollie_payment_id, "tr_eur0_ok")
        self.assertEqual(checkout_url, "https://checkout.mollie.com/test")
        self.assertEqual(Payment.objects.filter(order=order).count(), 1)
