"""Tests voor ``PaymentService.get_pending_checkout_url``.

Deze helper voedt de idempotency-replay van de webshop-checkout: bij een dubbele
submit haalt hij de bestaande Mollie-betaallink opnieuw op. Fail-open: elke
afwijking (geen pending payment, geen url, Mollie-fout) geeft ``None``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

from core.test_base import MadeFlowTestCase
from orders.models import Order
from payments.models import Payment
from payments.services import PaymentService


class GetPendingCheckoutUrlTests(MadeFlowTestCase):
    """Karakteriseert het fail-open-gedrag van get_pending_checkout_url."""

    # Vaste order_date: de helper raakt geen datums, dus een constante houdt de
    # fixture deterministisch (geen live-klok).
    _ORDER_DATE = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mollie_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="PAY-URL-001",
            order_date=self._ORDER_DATE,
            total=Decimal("25.00"),
            total_tax=Decimal("2.25"),
            status="pending",
            payment_method="mollie",
        )

    def _add_pending_payment(self, mollie_payment_id: str = "tr_PENDING") -> Payment:
        return Payment.objects.create(
            order=self.order,
            amount=self.order.total,
            status="pending",
            mollie_payment_id=mollie_payment_id,
        )

    @patch("payments.services.MollieClient")
    def test_pending_payment_returns_checkout_url(self, mock_client_cls: MagicMock) -> None:
        """Pending payment met een geldige Mollie-checkout_url geeft die url terug."""
        self._add_pending_payment()
        mock_mollie = MagicMock()
        mock_mollie.payments.get.return_value = MagicMock(
            checkout_url="https://checkout.mollie.com/replay"
        )
        mock_client_cls.return_value = mock_mollie

        result = PaymentService(tenant=self.tenant).get_pending_checkout_url(self.order)

        self.assertEqual(result, "https://checkout.mollie.com/replay")
        mock_mollie.payments.get.assert_called_once_with("tr_PENDING")

    @patch("payments.services.MollieClient")
    def test_no_pending_payment_returns_none(self, mock_client_cls: MagicMock) -> None:
        """Zonder pending payment wordt Mollie niet geraadpleegd en is het resultaat None."""
        mock_mollie = MagicMock()
        mock_client_cls.return_value = mock_mollie

        result = PaymentService(tenant=self.tenant).get_pending_checkout_url(self.order)

        self.assertIsNone(result)
        mock_mollie.payments.get.assert_not_called()

    @patch("payments.services.MollieClient")
    def test_mollie_lookup_exception_returns_none(self, mock_client_cls: MagicMock) -> None:
        """Een fout bij de Mollie-lookup is fail-open: None terug, geen exceptie."""
        self._add_pending_payment()
        mock_mollie = MagicMock()
        mock_mollie.payments.get.side_effect = Exception("mollie down")
        mock_client_cls.return_value = mock_mollie

        result = PaymentService(tenant=self.tenant).get_pending_checkout_url(self.order)

        self.assertIsNone(result)

    @patch("payments.services.MollieClient")
    def test_payment_without_checkout_url_returns_none(self, mock_client_cls: MagicMock) -> None:
        """Een pending payment waarvan Mollie geen checkout_url teruggeeft, geeft None."""
        self._add_pending_payment()
        mock_mollie = MagicMock()
        mock_mollie.payments.get.return_value = MagicMock(checkout_url=None)
        mock_client_cls.return_value = mock_mollie

        result = PaymentService(tenant=self.tenant).get_pending_checkout_url(self.order)

        self.assertIsNone(result)
