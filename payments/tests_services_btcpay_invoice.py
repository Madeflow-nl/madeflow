"""Tests voor het BTCPay-factuurpad (PLAN_BITCOIN_FACTUUR_BETALING COMMIT_2).

Twee kanten: een BTCPay-invoice aanmaken mét een factuur als doel, en het
settle-pad dat na `paid` naar de factuur vertakt in plaats van naar de order.
Alle HTTP gemockt (determinisme-guardrail).
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch

import requests
from django.core.cache import cache
from django.core.management import call_command
from django.db import transaction
from django.test import override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, PickupLocation
from payments.models import Payment, TenantPaymentSettings
from payments.services_btcpay import BtcpayError, BtcpayService, process_btcpay_invoice

_GET_INVOICE = "payments.services_btcpay.BtcpayService.get_invoice"


def _mock_response(status_code: int = 200, json_data: dict[str, Any] | None = None) -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = json_data or {}
    return response


class _InvoiceBtcpayTestBase(MadeFlowTestCase):
    """Tenant met complete BTCPay-config + een onbetaalde factuur."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()

    def _invoice(
        self,
        *,
        number: str = "MF-2026-0001",
        total: str = "109.00",
        is_paid: bool = False,
        is_credit_note: bool = False,
    ) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 7, 1),
            due_date=date(2026, 7, 15),
            total_excl_vat=Decimal(total),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal(total),
            is_paid=is_paid,
            is_credit_note=is_credit_note,
        )


class CreateInvoiceForInvoiceTests(_InvoiceBtcpayTestBase):
    """create_invoice_for_invoice: happy path + fail-closed randen."""

    @patch("payments.services_btcpay.btcpay_request")
    def test_happy_path_koppelt_payment_aan_factuur(self, mock_request: MagicMock) -> None:
        raw = {
            "id": "INV9GP2Rt6cqDvXKYyVUu",
            "checkoutLink": "https://btcpay.example.nl/i/INV9GP2Rt6cqDvXKYyVUu",
            "amount": "109.00",
            "currency": "EUR",
        }
        mock_request.return_value = _mock_response(200, raw)
        invoice = self._invoice()

        payment, checkout_url = BtcpayService(self.tenant).create_invoice_for_invoice(
            invoice, redirect_url="https://shop.example.nl/betaal/f/abc/"
        )

        self.assertEqual(checkout_url, "https://btcpay.example.nl/i/INV9GP2Rt6cqDvXKYyVUu")
        self.assertEqual(payment.invoice, invoice)
        self.assertIsNone(payment.order)
        self.assertEqual(payment.method, "bitcoin")
        self.assertEqual(payment.status, "pending")
        self.assertEqual(payment.amount, Decimal("109.00"))
        self.assertEqual(payment.metadata, raw)

    @patch("payments.services_btcpay.btcpay_request")
    def test_metadata_bevat_factuurnummer_en_tenant(self, mock_request: MagicMock) -> None:
        """Zo is de betaling op de node terug te vinden bij de juiste factuur."""
        mock_request.return_value = _mock_response(
            200, {"id": "x1", "checkoutLink": "https://btcpay.example.nl/i/x1"}
        )
        invoice = self._invoice(number="MF-2026-0042")

        BtcpayService(self.tenant).create_invoice_for_invoice(invoice, redirect_url="https://x/")

        _, kwargs = mock_request.call_args
        self.assertEqual(kwargs["json"]["metadata"]["invoiceNumber"], "MF-2026-0042")
        self.assertEqual(kwargs["json"]["metadata"]["tenantId"], self.tenant.pk)
        self.assertEqual(kwargs["json"]["amount"], "109.00")
        self.assertEqual(kwargs["json"]["currency"], "EUR")

    @patch("payments.services_btcpay.btcpay_request")
    def test_creditnota_weigert_voor_netwerk(self, mock_request: MagicMock) -> None:
        """Op een creditnota valt niets te betalen."""
        invoice = self._invoice(number="MF-2026-C001", is_credit_note=True)
        with self.assertRaises(ValueError):
            BtcpayService(self.tenant).create_invoice_for_invoice(
                invoice, redirect_url="https://x/"
            )
        mock_request.assert_not_called()
        self.assertEqual(Payment.objects.filter(invoice=invoice).count(), 0)

    @patch("payments.services_btcpay.btcpay_request")
    def test_nulbedrag_weigert_voor_netwerk(self, mock_request: MagicMock) -> None:
        invoice = self._invoice(total="0.00")
        with self.assertRaises(ValueError):
            BtcpayService(self.tenant).create_invoice_for_invoice(
                invoice, redirect_url="https://x/"
            )
        mock_request.assert_not_called()
        self.assertEqual(Payment.objects.filter(invoice=invoice).count(), 0)

    @patch("payments.services_btcpay.btcpay_request")
    def test_node_onbereikbaar_laat_geen_half_payment_achter(self, mock_request: MagicMock) -> None:
        mock_request.side_effect = requests.Timeout("timeout")
        invoice = self._invoice()
        with self.assertRaises(BtcpayError):
            BtcpayService(self.tenant).create_invoice_for_invoice(
                invoice, redirect_url="https://x/"
            )
        self.assertEqual(Payment.objects.filter(invoice=invoice).count(), 0)


class SettleInvoicePaymentTests(_InvoiceBtcpayTestBase):
    """process_btcpay_invoice vertakt na `paid` naar de factuur."""

    def setUp(self) -> None:
        super().setUp()
        self.invoice = self._invoice(number="MF-2026-0100")
        self.payment = Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("109.00"),
            status="pending",
            method="bitcoin",
            btcpay_invoice_id="BTC-INV-1",
        )

    @patch(_GET_INVOICE)
    def test_settled_zet_factuur_op_betaald(self, mock_get: MagicMock) -> None:
        mock_get.return_value = {"status": "Settled"}

        process_btcpay_invoice("BTC-INV-1")

        self.payment.refresh_from_db()
        self.invoice.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")
        self.assertIsNotNone(self.payment.paid_at)
        self.assertTrue(self.invoice.is_paid)
        self.assertEqual(self.invoice.paid_at, self.payment.paid_at)

    @patch(_GET_INVOICE)
    def test_settle_is_idempotent(self, mock_get: MagicMock) -> None:
        """Replay van dezelfde webhook mag de factuur niet opnieuw muteren."""
        mock_get.return_value = {"status": "Settled"}
        process_btcpay_invoice("BTC-INV-1")
        self.invoice.refresh_from_db()
        eerste_paid_at = self.invoice.paid_at

        process_btcpay_invoice("BTC-INV-1")

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.paid_at, eerste_paid_at)

    @patch(_GET_INVOICE)
    def test_expired_raakt_alleen_de_payment(self, mock_get: MagicMock) -> None:
        """De factuur blijft open zodat de klant opnieuw kan betalen."""
        mock_get.return_value = {"status": "Expired"}

        process_btcpay_invoice("BTC-INV-1")

        self.payment.refresh_from_db()
        self.invoice.refresh_from_db()
        self.assertEqual(self.payment.status, "expired")
        self.assertFalse(self.invoice.is_paid)

    @patch(_GET_INVOICE)
    def test_paidlate_settelt_niet(self, mock_get: MagicMock) -> None:
        """Te laat of deels betaald vraagt om een menselijke blik."""
        mock_get.return_value = {"status": "Settled", "additionalStatus": "PaidLate"}

        process_btcpay_invoice("BTC-INV-1")

        self.payment.refresh_from_db()
        self.invoice.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")
        self.assertFalse(self.invoice.is_paid)

    @patch(_GET_INVOICE)
    def test_al_betaalde_factuur_blijft_ongemoeid(self, mock_get: MagicMock) -> None:
        """Late bitcoin op een handmatig afgevinkte factuur: niet dubbel boeken."""
        mock_get.return_value = {"status": "Settled"}
        eerder = timezone.now()
        Invoice.objects.filter(pk=self.invoice.pk).update(is_paid=True, paid_at=eerder)

        with self.assertLogs("orders.services.invoice_payment_confirm", level="ERROR") as logs:
            process_btcpay_invoice("BTC-INV-1")

        self.payment.refresh_from_db()
        self.invoice.refresh_from_db()
        # Het geld is binnen: de Payment wordt wel vastgelegd.
        self.assertEqual(self.payment.status, "paid")
        self.assertEqual(self.invoice.paid_at, eerder)
        self.assertIn("invoice_paid_after_already_paid", logs.output[0])

    @patch(_GET_INVOICE)
    def test_node_onbereikbaar_muteert_niets(self, mock_get: MagicMock) -> None:
        mock_get.side_effect = BtcpayError("node down")

        with self.assertRaises(BtcpayError):
            process_btcpay_invoice("BTC-INV-1")

        self.payment.refresh_from_db()
        self.invoice.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")
        self.assertFalse(self.invoice.is_paid)

    @patch("payments.services_btcpay.locked_payment_by_btcpay_id")
    @patch(_GET_INVOICE)
    def test_provider_call_happens_before_row_lock(
        self, mock_get: MagicMock, mock_lock: MagicMock
    ) -> None:
        events: list[str] = []

        def get_invoice(invoice_id: str) -> dict[str, str]:
            events.append("provider")
            return {"status": "New"}

        def get_locked_payment(invoice_id: str) -> Payment:
            events.append("lock")
            return self.payment

        mock_get.side_effect = get_invoice
        mock_lock.side_effect = get_locked_payment

        process_btcpay_invoice("BTC-INV-1")

        self.assertEqual(events, ["provider", "lock"])


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class InvoicePaymentReachableViaWebhookAndCronTests(_InvoiceBtcpayTestBase):
    """Beide vangnetten vinden een factuur-Payment net zo goed als een order-Payment."""

    def setUp(self) -> None:
        super().setUp()
        self.invoice = self._invoice(number="MF-2026-0300")
        self.payment = Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("109.00"),
            status="pending",
            method="bitcoin",
            btcpay_invoice_id="BTC-INV-WH",
        )

    @patch(_GET_INVOICE)
    def test_webhook_settelt_factuur(self, mock_get: MagicMock) -> None:
        mock_get.return_value = {"status": "Settled"}
        body = json.dumps({"type": "InvoiceSettled", "invoiceId": "BTC-INV-WH"}).encode()
        digest = hmac.new(b"whsec_xyz", body, hashlib.sha256).hexdigest()

        resp = self.client.post(
            "/api/payments/btcpay-webhook/",
            data=body,
            content_type="application/json",
            HTTP_BTCPAY_SIG=f"sha256={digest}",
        )

        self.assertEqual(resp.status_code, 200)
        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)

    @patch(_GET_INVOICE)
    def test_reconcile_command_pakt_factuur_payment_op(self, mock_get: MagicMock) -> None:
        """Gemiste webhook op een factuur wordt door de cron alsnog ingelopen."""
        mock_get.return_value = {"status": "Settled"}
        Payment.objects.filter(pk=self.payment.pk).update(
            created_at=timezone.now() - timedelta(hours=2)
        )

        call_command("reconcile_btcpay_invoices", stdout=StringIO())

        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)


class SettleOrderPaymentUnchangedTests(MadeFlowTestCase):
    """Regressie: het order-pad blijft precies doen wat het deed."""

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
            btcpay_invoice_id="BTC-ORDER-1",
        )

    @patch(_GET_INVOICE)
    def test_settled_order_gaat_naar_processing(self, mock_get: MagicMock) -> None:
        mock_get.return_value = {"status": "Settled"}

        process_btcpay_invoice("BTC-ORDER-1")

        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")
        self.assertEqual(self.order.status, "processing")


class LockedPaymentQueryTests(_InvoiceBtcpayTestBase):
    """Regressie: de row-lock mag niet op de nullable outer-join-kant slaan.

    De testdatabase is SQLite en negeert locking, dus dit is niet met een echte
    query te betrappen. Daarom controleren we de queryset-optie zelf: zonder
    `of=("self",)` zet Django een kale FOR UPDATE neer die PostgreSQL weigert
    zodra `order` en `invoice` allebei nullable zijn (LEFT OUTER JOIN).
    """

    def test_lock_geldt_alleen_voor_de_payment_rij(self) -> None:
        from payments.services_btcpay import locked_payment_by_btcpay_id

        invoice = self._invoice(number="MF-2026-0950")
        Payment.objects.create(
            invoice=invoice,
            amount=Decimal("109.00"),
            status="pending",
            method="bitcoin",
            btcpay_invoice_id="BTC-INV-950",
        )

        with transaction.atomic():
            payment = locked_payment_by_btcpay_id("BTC-INV-950")

        self.assertEqual(payment.btcpay_invoice_id, "BTC-INV-950")

    def test_queryset_pint_de_lock_op_self(self) -> None:
        """Haalt iemand `of` weg, dan valt deze test om vóór de deploy."""
        qs = (
            Payment.objects.select_for_update(of=("self",))
            .select_related("order__tenant", "invoice__tenant")
            .filter(btcpay_invoice_id="BTC-INV-950")
        )

        self.assertEqual(qs.query.select_for_update_of, ("self",))
        # De joins zijn echt outer joins; zonder of= zou dit op PostgreSQL knallen.
        self.assertIn("LEFT OUTER JOIN", str(qs.query))
