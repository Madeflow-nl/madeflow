"""Tests voor de kassa-afronding na een settled bitcoin-betaling (COMMIT_2).

Borgt dat ``_settle_order_after_payment`` dezelfde twee trappen doet als de
Mollie-webhook: een kassa-afhaal gaat direct naar ``completed`` (afgehaald) en
slaat de generieke transitie over, een toonbankverkoop wordt na ``processing``
afgerond met bon. Het webshop-pad blijft ongewijzigd; dat is de regressietest die
bewijst dat we het bewezen pad niet raken.

Alle HTTP is gemockt (determinisme-guardrail: geen live netwerk).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from payments.models import Payment, TenantPaymentSettings
from payments.services_btcpay import process_btcpay_invoice

_GET_INVOICE = "payments.services_btcpay.BtcpayService.get_invoice"


class _KassaSettleTestBase(MadeFlowTestCase):
    """Tenant met complete BTCPay-config plus een afhaallocatie."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel BTC", type="shop", is_active=True
        )

    def _order(
        self,
        *,
        fulfilment_type: str,
        status: str,
        invoice_id: str,
        marker: bool = False,
        receipt_email: str = "",
    ) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method="bitcoin",
            fulfilment_type=fulfilment_type,
            order_date=timezone.now(),
            total=Decimal("12.50"),
            pickup_date=date(2026, 8, 1),
            pickup_location=self.location,
            kassa_settle_on_payment=marker,
            receipt_email=receipt_email,
        )
        Payment.objects.create(
            order=order,
            amount=Decimal("12.50"),
            status="pending",
            method="bitcoin",
            btcpay_invoice_id=invoice_id,
        )
        return order


class BitcoinCounterSaleSettleTests(_KassaSettleTestBase):
    """Toonbankverkoop: settled bitcoin rondt de verkoop af, net als iDEAL."""

    @patch(_GET_INVOICE)
    def test_settled_counter_order_wordt_completed(self, mock_get: MagicMock) -> None:
        mock_get.return_value = {"status": "Settled"}
        order = self._order(fulfilment_type="counter", status="pending", invoice_id="BTC-CNT-1")

        process_btcpay_invoice("BTC-CNT-1")

        order.refresh_from_db()
        # Zonder de counter-afronding zou hij op 'processing' blijven staan en
        # was de verkoop aan de toonbank nooit klaar.
        self.assertEqual(order.status, "completed")

    @patch("orders.services.receipt.enqueue_receipt")
    @patch(_GET_INVOICE)
    def test_settled_counter_order_verstuurt_bon(
        self, mock_get: MagicMock, mock_receipt: MagicMock
    ) -> None:
        mock_get.return_value = {"status": "Settled"}
        order = self._order(
            fulfilment_type="counter",
            status="pending",
            invoice_id="BTC-CNT-2",
            receipt_email="klant@voorbeeld.nl",
        )

        process_btcpay_invoice("BTC-CNT-2")

        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        mock_receipt.assert_called_once()

    @patch(_GET_INVOICE)
    def test_herhaalde_webhook_rondt_niet_dubbel_af(self, mock_get: MagicMock) -> None:
        mock_get.return_value = {"status": "Settled"}
        order = self._order(fulfilment_type="counter", status="pending", invoice_id="BTC-CNT-3")

        process_btcpay_invoice("BTC-CNT-3")
        process_btcpay_invoice("BTC-CNT-3")

        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.payments.filter(status="paid").count(), 1)


class BitcoinPickupSettleTests(_KassaSettleTestBase):
    """Afhaal aan de balie: settled bitcoin zet de order op afgehaald."""

    @patch(_GET_INVOICE)
    def test_afhaal_met_marker_wordt_completed(self, mock_get: MagicMock) -> None:
        mock_get.return_value = {"status": "Settled"}
        order = self._order(
            fulfilment_type="pickup",
            status="ready_pickup",
            invoice_id="BTC-PU-1",
            marker=True,
        )

        process_btcpay_invoice("BTC-PU-1")

        order.refresh_from_db()
        # Direct naar afgehaald, nooit de terugval naar 'processing'.
        self.assertEqual(order.status, "completed")
        self.assertFalse(order.kassa_settle_on_payment)

    @patch(_GET_INVOICE)
    def test_afhaal_zonder_marker_valt_niet_ten_onrechte_af(self, mock_get: MagicMock) -> None:
        mock_get.return_value = {"status": "Settled"}
        order = self._order(
            fulfilment_type="pickup",
            status="pending",
            invoice_id="BTC-PU-2",
            marker=False,
        )

        process_btcpay_invoice("BTC-PU-2")

        order.refresh_from_db()
        # Online vooruitbetaalde afhaal: gewoon het generieke pad.
        self.assertEqual(order.status, "processing")


class BitcoinWebshopPathUnchangedTests(_KassaSettleTestBase):
    """Regressie: het webshop-pad doet precies wat het deed."""

    @patch(_GET_INVOICE)
    def test_webshop_order_blijft_processing(self, mock_get: MagicMock) -> None:
        mock_get.return_value = {"status": "Settled"}
        order = self._order(fulfilment_type="pickup", status="pending", invoice_id="BTC-WEB-1")

        process_btcpay_invoice("BTC-WEB-1")

        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    @patch(_GET_INVOICE)
    def test_geannuleerde_order_wordt_niet_heropend(self, mock_get: MagicMock) -> None:
        mock_get.return_value = {"status": "Settled"}
        order = self._order(fulfilment_type="counter", status="cancelled", invoice_id="BTC-CAN-1")

        process_btcpay_invoice("BTC-CAN-1")

        order.refresh_from_db()
        payment = order.payments.get()
        # Geld blijft traceerbaar (payment paid), order blijft geannuleerd.
        self.assertEqual(order.status, "cancelled")
        self.assertEqual(payment.status, "paid")
