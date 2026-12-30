"""Tests voor de BTCPay-webhook + settle-pad (PLAN_BITCOIN_BETAALMETHODE COMMIT_4).

HMAC over de raw body is de buitendeur; daarna wordt de invoice ALTIJD
server-side herverifieerd (payload nooit vertrouwd). Misbruikscenario's:
vervalste handtekening, replay, verkeerd tenant-secret, niet-settled fetch.
Alle BTCPay-calls gemockt (determinisme-guardrail).
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order, PickupLocation
from payments.models import Payment, TenantPaymentSettings

_WEBHOOK_URL = "/api/payments/btcpay-webhook/"
_GET_INVOICE = "payments.services_btcpay.BtcpayService.get_invoice"
_SECRET = "whsec_xyz"


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class _BtcpayWebhookTestBase(TwoTenantTestCase):
    """Geconfigureerde tenant + pending bitcoin-order met Payment."""

    def setUp(self) -> None:
        super().setUp()
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = _SECRET
        settings_obj.save()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel BTC", type="shop", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="bitcoin",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            pickup_date=date(2026, 8, 1),
            pickup_location=self.location,
        )
        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("12.50"),
            status="pending",
            method="bitcoin",
            btcpay_invoice_id="inv_abc123",
        )

    def _post_webhook(
        self, payload: dict[str, Any], secret: str | None = _SECRET, sig: str | None = None
    ) -> Any:
        body = json.dumps(payload).encode()
        headers: dict[str, Any] = {}
        if sig is not None:
            headers["HTTP_BTCPAY_SIG"] = sig
        elif secret is not None:
            digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
            headers["HTTP_BTCPAY_SIG"] = f"sha256={digest}"
        return self.client.post(_WEBHOOK_URL, data=body, content_type="application/json", **headers)

    def _settled_invoice(self, additional: str = "None") -> dict[str, Any]:
        return {
            "id": "inv_abc123",
            "status": "Settled",
            "additionalStatus": additional,
            "amount": "12.50",
            "currency": "EUR",
        }


class BtcpayWebhookSettleTests(_BtcpayWebhookTestBase):
    """Happy path + idempotentie."""

    @patch(_GET_INVOICE)
    def test_valid_hmac_and_settled_settles_order(self, mock_get: MagicMock) -> None:
        mock_get.return_value = self._settled_invoice()
        resp = self._post_webhook({"type": "InvoiceSettled", "invoiceId": "inv_abc123"})
        self.assertEqual(resp.status_code, 200)
        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")
        self.assertIsNotNone(self.payment.paid_at)
        self.assertEqual(self.order.status, "processing")
        # Server-side herverificatie gebeurde echt.
        mock_get.assert_called_once_with("inv_abc123")

    @patch(_GET_INVOICE)
    def test_replay_is_idempotent(self, mock_get: MagicMock) -> None:
        """Replay van een oude settled-webhook: geen dubbele transitie/side-effects."""
        mock_get.return_value = self._settled_invoice()
        self._post_webhook({"type": "InvoiceSettled", "invoiceId": "inv_abc123"})
        self.payment.refresh_from_db()
        first_paid_at = self.payment.paid_at

        resp = self._post_webhook({"type": "InvoiceSettled", "invoiceId": "inv_abc123"})
        self.assertEqual(resp.status_code, 200)
        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")
        self.assertEqual(self.payment.paid_at, first_paid_at)
        self.assertEqual(self.order.status, "processing")


class BtcpayWebhookSignatureTests(_BtcpayWebhookTestBase):
    """Vervalste of ontbrekende handtekening: 200, nul mutaties."""

    @patch(_GET_INVOICE)
    def test_invalid_signature_changes_nothing(self, mock_get: MagicMock) -> None:
        resp = self._post_webhook(
            {"type": "InvoiceSettled", "invoiceId": "inv_abc123"}, sig="sha256=deadbeef"
        )
        self.assertEqual(resp.status_code, 200)
        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")
        self.assertEqual(self.order.status, "pending")
        mock_get.assert_not_called()

    @patch(_GET_INVOICE)
    def test_missing_signature_changes_nothing(self, mock_get: MagicMock) -> None:
        resp = self._post_webhook(
            {"type": "InvoiceSettled", "invoiceId": "inv_abc123"}, secret=None
        )
        self.assertEqual(resp.status_code, 200)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")
        mock_get.assert_not_called()

    @patch(_GET_INVOICE)
    def test_signature_with_other_tenant_secret_rejected(self, mock_get: MagicMock) -> None:
        """Webhook voor tenant A afgetekend met het secret van tenant B: geweigerd."""
        other_settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.other_tenant)
        other_settings.btcpay_webhook_secret = "whsec_van_b"
        other_settings.save()
        resp = self._post_webhook(
            {"type": "InvoiceSettled", "invoiceId": "inv_abc123"}, secret="whsec_van_b"
        )
        self.assertEqual(resp.status_code, 200)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")
        mock_get.assert_not_called()

    @patch(_GET_INVOICE)
    def test_unknown_invoice_id_changes_nothing(self, mock_get: MagicMock) -> None:
        resp = self._post_webhook({"type": "InvoiceSettled", "invoiceId": "bestaat_niet"})
        self.assertEqual(resp.status_code, 200)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")
        mock_get.assert_not_called()


class BtcpayWebhookVerificationTests(_BtcpayWebhookTestBase):
    """Server-side herverificatie wint altijd van de payload."""

    @patch(_GET_INVOICE)
    def test_valid_hmac_but_fetch_not_settled_no_settle(self, mock_get: MagicMock) -> None:
        """Payload roept Settled, maar de node zegt Processing: geen settle."""
        mock_get.return_value = {"id": "inv_abc123", "status": "Processing"}
        self._post_webhook({"type": "InvoiceSettled", "invoiceId": "inv_abc123"})
        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")
        self.assertEqual(self.order.status, "pending")

    @patch(_GET_INVOICE)
    def test_expired_marks_payment_order_stays_pending(self, mock_get: MagicMock) -> None:
        """Verlopen invoice: Payment expired, order blijft pending (retry-pad)."""
        mock_get.return_value = {"id": "inv_abc123", "status": "Expired"}
        self._post_webhook({"type": "InvoiceExpired", "invoiceId": "inv_abc123"})
        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.payment.status, "expired")
        self.assertEqual(self.order.status, "pending")

    @patch(_GET_INVOICE)
    def test_invalid_marks_payment_failed_order_stays_pending(self, mock_get: MagicMock) -> None:
        mock_get.return_value = {"id": "inv_abc123", "status": "Invalid"}
        self._post_webhook({"type": "InvoiceInvalid", "invoiceId": "inv_abc123"})
        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.payment.status, "failed")
        self.assertEqual(self.order.status, "pending")

    @patch(_GET_INVOICE)
    def test_paid_late_logs_error_no_settle(self, mock_get: MagicMock) -> None:
        mock_get.return_value = self._settled_invoice(additional="PaidLate")
        with self.assertLogs("payments.services_btcpay", level="ERROR") as logs:
            self._post_webhook({"type": "InvoiceSettled", "invoiceId": "inv_abc123"})
        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")
        self.assertEqual(self.order.status, "pending")
        self.assertTrue(any("btcpay_suspect_payment_needs_review" in line for line in logs.output))

    @patch(_GET_INVOICE)
    def test_paid_partial_logs_error_no_settle(self, mock_get: MagicMock) -> None:
        mock_get.return_value = self._settled_invoice(additional="PaidPartial")
        with self.assertLogs("payments.services_btcpay", level="ERROR"):
            self._post_webhook({"type": "InvoiceSettled", "invoiceId": "inv_abc123"})
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")

    @patch(_GET_INVOICE)
    def test_settle_on_cancelled_order_logs_keeps_status(self, mock_get: MagicMock) -> None:
        """Betaald na annulering: Payment vastgelegd (geld traceerbaar), order blijft cancelled."""
        self.order.status = "cancelled"
        self.order.save(update_fields=["status"])
        mock_get.return_value = self._settled_invoice()
        with self.assertLogs("payments.services_btcpay", level="ERROR") as logs:
            self._post_webhook({"type": "InvoiceSettled", "invoiceId": "inv_abc123"})
        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")
        self.assertEqual(self.order.status, "cancelled")
        self.assertTrue(any("order_paid_after_cancellation" in line for line in logs.output))

    @patch(_GET_INVOICE)
    def test_malformed_body_changes_nothing(self, mock_get: MagicMock) -> None:
        resp = self.client.post(_WEBHOOK_URL, data=b"geen json", content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")
        mock_get.assert_not_called()
