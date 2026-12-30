"""Opnieuw betalen trekt een betaalde bijbetaling af (koude blik BakteamROOD golf A, should).

Een klant wijzigt een nog onbetaalde Mollie-bestelling en betaalt alleen de
bijbetaling. Die activeert de bestelling niet; "opnieuw betalen" rekende daarna
het volle nieuwe totaal, zodat het verschil dubbel betaald werd.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, cast
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order
from payments.models import Payment
from payments.services_modification import paid_modification_total, retry_charge_amount


class RetryAmountTestBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="RETRY-MOD-1",
            order_date=timezone.now(),
            total=Decimal("25.00"),
            total_tax=Decimal("2.06"),
            payment_method="mollie",
            status="pending",
            tracking_token=uuid.uuid4(),
        )
        self.url = f"/betaling/opnieuw/{self.order.tracking_token}/"

    def _payment(self, amount: str, status: str, purpose: str) -> Payment:
        return Payment.objects.create(
            order=self.order,
            mollie_payment_id=f"tr_{uuid.uuid4().hex[:8]}",
            amount=Decimal(amount),
            status=status,
            purpose=purpose,
        )


class RetryAmountServiceTests(RetryAmountTestBase):
    def test_zonder_bijbetaling_het_volle_totaal(self) -> None:
        self._payment("25.00", "expired", Payment.PURPOSE_ORDER)
        self._payment("10.50", "expired", Payment.PURPOSE_MODIFICATION)
        self.assertEqual(paid_modification_total(self.order), Decimal("0"))
        self.assertIsNone(retry_charge_amount(self.order))

    def test_betaalde_bijbetaling_gaat_eraf(self) -> None:
        self._payment("10.50", "paid", Payment.PURPOSE_MODIFICATION)
        self.assertEqual(paid_modification_total(self.order), Decimal("10.50"))
        self.assertEqual(retry_charge_amount(self.order), Decimal("14.50"))

    def test_teruggestorte_bijbetaling_telt_niet(self) -> None:
        """Wijziging niet doorgevoerd en teruggestort: opnieuw betalen = het volle totaal."""
        from payments.models import Refund

        payment = self._payment("8.00", "paid", Payment.PURPOSE_MODIFICATION)
        Refund.objects.create(payment=payment, amount=Decimal("8.00"), status="refunded")
        Refund.objects.create(payment=payment, amount=Decimal("8.00"), status="failed")
        self.assertEqual(paid_modification_total(self.order), Decimal("0"))
        self.assertIsNone(retry_charge_amount(self.order))


class RetryAmountViewTests(RetryAmountTestBase):
    @patch("shop.views.status.PaymentService")
    def test_mollie_rekent_alleen_het_restant(self, mock_service: MagicMock) -> None:
        self._payment("10.50", "paid", Payment.PURPOSE_MODIFICATION)
        mock_service.return_value.create_payment.return_value = (None, "https://mollie.test/x")

        resp = self.client.post(self.url, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        kwargs = mock_service.return_value.create_payment.call_args.kwargs
        self.assertEqual(kwargs["amount"], Decimal("14.50"))

    @patch("pricing.services.bitcoin_gate_open", return_value=True)
    @patch("shop.views.status.BtcpayService")
    def test_bitcoin_rekent_alleen_het_restant(
        self, mock_btc: MagicMock, mock_gate: MagicMock
    ) -> None:
        from shop.tests_payment_retry_bitcoin import _RetryTestBase

        _RetryTestBase._enable_bitcoin(cast(Any, self))
        self._payment("10.50", "paid", Payment.PURPOSE_MODIFICATION)
        mock_btc.return_value.create_invoice.return_value = (None, "https://btcpay.test/i/x")

        resp = self.client.post(self.url, {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        kwargs = mock_btc.return_value.create_invoice.call_args.kwargs
        self.assertEqual(kwargs["amount"], Decimal("14.50"))

    @patch("shop.views.status.PaymentService")
    def test_niets_meer_te_betalen_start_geen_betaling(self, mock_service: MagicMock) -> None:
        self._payment("25.00", "paid", Payment.PURPOSE_MODIFICATION)

        from alerts.models import Alert

        with self.assertLogs("shop.views.status", level="ERROR") as logs:
            resp = self.client.post(self.url, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 409)
        self.assertIn("payment_retry_nothing_left", logs.output[0])
        mock_service.return_value.create_payment.assert_not_called()
        html = resp.content.decode()
        self.assertIn("Op deze bestelling staat al genoeg betaald", html)
        self.assertNotIn("Er is geen bedrag afgeschreven", html)
        self.assertNotIn("Opnieuw betalen", html)
        self.assertTrue(
            Alert.objects.filter(
                alert_type="payment_without_order_activation", related_object_id=self.order.pk
            ).exists()
        )
