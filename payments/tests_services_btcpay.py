"""Tests voor BtcpayService (PLAN_BITCOIN_BETAALMETHODE COMMIT_2).

Alle HTTP is gemockt (determinisme-guardrail: geen live netwerk). Dekt de
fail-closed contracten: geen config = weigeren, bedrag <= 0 = ValueError vóór
enige externe call, node-fout = nette exception zonder half Payment-record.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

import requests
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from payments.models import Payment, TenantPaymentSettings
from payments.services_btcpay import BtcpayError, BtcpayService, verify_btcpay_credentials


def _mock_response(status_code: int = 200, json_data: dict[str, Any] | None = None) -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = json_data or {}
    return response


class _BtcpayTestBase(MadeFlowTestCase):
    """Tenant met complete BTCPay-config + een bestelbare order."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()  # health-cache mag niet lekken tussen tests
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel BTC", type="shop", is_active=True
        )

    def _order(self, total: str = "12.50") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="bitcoin",
            order_date=timezone.now(),
            total=Decimal(total),
            pickup_date=date(2026, 8, 1),
            pickup_location=self.location,
        )


class BtcpayServiceInitTests(_BtcpayTestBase):
    """Fail-closed init: zonder complete config geen service."""

    def test_init_without_config_raises_improperly_configured(self) -> None:
        bare_tenant = Tenant.objects.create(name="Zonder BTC", slug="zonder-btc")
        with self.assertRaises(ImproperlyConfigured):
            BtcpayService(bare_tenant)

    def test_init_with_partial_config_raises_improperly_configured(self) -> None:
        """Eén ontbrekend veld = niet-gekoppeld = weigeren (fail-closed)."""
        settings_obj = self.tenant.payment_settings
        settings_obj.btcpay_webhook_secret = ""
        settings_obj.save()
        with self.assertRaises(ImproperlyConfigured):
            BtcpayService(self.tenant)

    def test_init_with_complete_config_succeeds(self) -> None:
        service = BtcpayService(self.tenant)
        self.assertEqual(service.tenant, self.tenant)

    def test_init_with_path_like_store_id_is_rejected(self) -> None:
        settings_obj = self.tenant.payment_settings
        settings_obj.btcpay_store_id = "../admin"
        settings_obj.save(update_fields=["btcpay_store_id"])

        with self.assertRaises(BtcpayError):
            BtcpayService(self.tenant)


class BtcpayCreateInvoiceTests(_BtcpayTestBase):
    """create_invoice: happy path + fail-closed randen."""

    @patch("payments.services_btcpay.btcpay_request")
    def test_create_invoice_happy_path(self, mock_request: MagicMock) -> None:
        raw = {
            "id": "9GP2Rt6cqDvXKYyVUuvQzS",
            "checkoutLink": "https://btcpay.example.nl/i/9GP2Rt6cqDvXKYyVUuvQzS",
            "amount": "12.50",
            "currency": "EUR",
        }
        mock_request.return_value = _mock_response(200, raw)
        order = self._order()

        payment, checkout_url = BtcpayService(self.tenant).create_invoice(
            order, redirect_url="https://shop.example.nl/status/x/"
        )

        self.assertEqual(checkout_url, "https://btcpay.example.nl/i/9GP2Rt6cqDvXKYyVUuvQzS")
        self.assertEqual(payment.btcpay_invoice_id, "9GP2Rt6cqDvXKYyVUuvQzS")
        self.assertEqual(payment.status, "pending")
        self.assertEqual(payment.method, "bitcoin")
        self.assertEqual(payment.amount, Decimal("12.50"))
        self.assertIsNone(payment.mollie_payment_id)
        # Koersvastlegging: raw response in metadata (patroon Mollie-response).
        self.assertEqual(payment.metadata, raw)
        # De call ging naar de store van déze tenant, in EUR.
        _, kwargs = mock_request.call_args
        self.assertIn("/api/v1/stores/store123/invoices", mock_request.call_args[0][1])
        self.assertEqual(kwargs["json"]["amount"], "12.50")
        self.assertEqual(kwargs["json"]["currency"], "EUR")
        self.assertEqual(
            kwargs["json"]["checkout"]["redirectURL"], "https://shop.example.nl/status/x/"
        )

    @patch("payments.services_btcpay.btcpay_request")
    def test_create_invoice_zero_amount_raises_before_network(
        self, mock_request: MagicMock
    ) -> None:
        """EUR 0 hoort via settle_zero_amount_order, nooit via BTCPay."""
        order = self._order(total="0.00")
        with self.assertRaises(ValueError):
            BtcpayService(self.tenant).create_invoice(order, redirect_url="https://x/")
        mock_request.assert_not_called()
        self.assertEqual(Payment.objects.filter(order=order).count(), 0)

    @patch("payments.services_btcpay.btcpay_request")
    def test_create_invoice_timeout_raises_no_half_payment(self, mock_request: MagicMock) -> None:
        mock_request.side_effect = requests.Timeout("timeout")
        order = self._order()
        with self.assertRaises(BtcpayError):
            BtcpayService(self.tenant).create_invoice(order, redirect_url="https://x/")
        self.assertEqual(Payment.objects.filter(order=order).count(), 0)

    @patch("payments.services_btcpay.btcpay_request")
    def test_create_invoice_http_error_raises_no_half_payment(
        self, mock_request: MagicMock
    ) -> None:
        mock_request.return_value = _mock_response(403, {"message": "forbidden"})
        order = self._order()
        with self.assertRaises(BtcpayError):
            BtcpayService(self.tenant).create_invoice(order, redirect_url="https://x/")
        self.assertEqual(Payment.objects.filter(order=order).count(), 0)

    def test_unconfigured_tenant_cannot_create_invoice_no_payment(self) -> None:
        """Tenant zonder config: exception vóór alles, geen Payment-record."""
        bare_tenant = Tenant.objects.create(name="Los Zand", slug="los-zand")
        with self.assertRaises(ImproperlyConfigured):
            BtcpayService(bare_tenant)
        self.assertEqual(Payment.objects.count(), 0)


class BtcpayGetInvoiceTests(_BtcpayTestBase):
    """get_invoice: server-side herverificatie (webhook vertrouwt nooit de payload)."""

    @patch("payments.services_btcpay.btcpay_request")
    def test_get_invoice_fetches_from_own_store(self, mock_request: MagicMock) -> None:
        raw = {"id": "inv123", "status": "Settled"}
        mock_request.return_value = _mock_response(200, raw)

        data = BtcpayService(self.tenant).get_invoice("inv123")

        self.assertEqual(data, raw)
        self.assertIn("/api/v1/stores/store123/invoices/inv123", mock_request.call_args[0][1])

    @patch("payments.services_btcpay.btcpay_request")
    def test_get_invoice_error_raises(self, mock_request: MagicMock) -> None:
        mock_request.return_value = _mock_response(404, {"message": "not found"})
        with self.assertRaises(BtcpayError):
            BtcpayService(self.tenant).get_invoice("bestaat-niet")


def _mock_list_response(
    status_code: int = 200, json_data: list[dict[str, Any]] | None = None
) -> MagicMock:
    """Response-mock voor endpoints die een array teruggeven (payment-methods)."""
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = json_data if json_data is not None else []
    return response


def _payment_methods(
    *, activated: bool = True, link: str = "lightning:lnbc18020n1p4g2mlu"
) -> list[dict[str, Any]]:
    """Payload naar het model van de echte node: BTC-LN, BTC-CHAIN en BTC-LNURL."""
    return [
        {
            "paymentMethodId": "BTC-LN",
            "activated": activated,
            "destination": "lnbc18020n1p4g2mlu",
            "paymentLink": link,
            "amount": "0.00001802",
            "rate": "55514.1",
        },
        {
            "paymentMethodId": "BTC-CHAIN",
            "activated": True,
            "destination": "bc1qfn2vzncmahw48ta8q5c6xsfjjcn982f3f8h2qu",
            "paymentLink": "bitcoin:bc1qfn2vzncmahw48ta8q5c6xsfjjcn982f3f8h2qu",
            "amount": "0.00001802",
            "rate": "55514.1",
        },
        {
            "paymentMethodId": "BTC-LNURL",
            "activated": True,
            "destination": None,
            "paymentLink": "lightning:lnurl1dp68gurn8ghj7urp0yhx6ctyv4nxcmmh9ehxct6",
            "amount": "0.00001802",
            "rate": "55514.1",
        },
    ]


class BtcpayLightningLinkTests(_BtcpayTestBase):
    """get_lightning_payment_link: de bolt11-URI voor de QR aan de toonbank."""

    @patch("payments.services_btcpay.btcpay_request")
    def test_returns_bolt11_uri_of_lightning_method(self, mock_request: MagicMock) -> None:
        mock_request.return_value = _mock_list_response(200, _payment_methods())

        link = BtcpayService(self.tenant).get_lightning_payment_link("inv123")

        # Precies de paymentLink van BTC-LN, inclusief het lightning:-voorvoegsel
        # dat BTCPay al meelevert (niet die van LNURL of on-chain).
        self.assertEqual(link, "lightning:lnbc18020n1p4g2mlu")
        self.assertIn(
            "/api/v1/stores/store123/invoices/inv123/payment-methods",
            mock_request.call_args[0][1],
        )

    @patch("payments.services_btcpay.btcpay_request")
    def test_missing_lightning_method_raises(self, mock_request: MagicMock) -> None:
        only_onchain = [m for m in _payment_methods() if m["paymentMethodId"] == "BTC-CHAIN"]
        mock_request.return_value = _mock_list_response(200, only_onchain)

        with self.assertRaises(BtcpayError):
            BtcpayService(self.tenant).get_lightning_payment_link("inv123")

    @patch("payments.services_btcpay.btcpay_request")
    def test_deactivated_lightning_method_raises(self, mock_request: MagicMock) -> None:
        mock_request.return_value = _mock_list_response(200, _payment_methods(activated=False))

        with self.assertRaises(BtcpayError):
            BtcpayService(self.tenant).get_lightning_payment_link("inv123")

    @patch("payments.services_btcpay.btcpay_request")
    def test_empty_payment_link_raises_no_blank_qr(self, mock_request: MagicMock) -> None:
        mock_request.return_value = _mock_list_response(200, _payment_methods(link=""))

        with self.assertRaises(BtcpayError):
            BtcpayService(self.tenant).get_lightning_payment_link("inv123")

    @patch("payments.services_btcpay.btcpay_request")
    def test_node_error_raises(self, mock_request: MagicMock) -> None:
        mock_request.return_value = _mock_list_response(502, [])

        with self.assertRaises(BtcpayError):
            BtcpayService(self.tenant).get_lightning_payment_link("inv123")

    @patch("payments.services_btcpay.btcpay_request")
    def test_unreachable_node_raises(self, mock_request: MagicMock) -> None:
        mock_request.side_effect = requests.ConnectionError("boom")

        with self.assertRaises(BtcpayError):
            BtcpayService(self.tenant).get_lightning_payment_link("inv123")


class BtcpayExplicitAmountTests(_BtcpayTestBase):
    """create_invoice met een expliciet bedrag: het afhaal-restbedrag-pad."""

    @patch("payments.services_btcpay.btcpay_request")
    def test_explicit_amount_overrides_order_total(self, mock_request: MagicMock) -> None:
        raw = {"id": "inv_rest", "checkoutLink": "https://btcpay.example.nl/i/inv_rest"}
        mock_request.return_value = _mock_response(200, raw)
        order = self._order(total="50.00")

        payment, _url = BtcpayService(self.tenant).create_invoice(
            order, redirect_url="https://shop.example.nl/status/x/", amount=Decimal("12.50")
        )

        # Het restbedrag, niet het ordertotaal: anders betaalt een deels
        # vooruitbetaalde klant aan de balie het volle bedrag nog een keer.
        self.assertEqual(payment.amount, Decimal("12.50"))
        _, kwargs = mock_request.call_args
        self.assertEqual(kwargs["json"]["amount"], "12.50")

    @patch("payments.services_btcpay.btcpay_request")
    def test_without_amount_uses_order_total(self, mock_request: MagicMock) -> None:
        raw = {"id": "inv_full", "checkoutLink": "https://btcpay.example.nl/i/inv_full"}
        mock_request.return_value = _mock_response(200, raw)
        order = self._order(total="50.00")

        payment, _url = BtcpayService(self.tenant).create_invoice(
            order, redirect_url="https://shop.example.nl/status/x/"
        )

        self.assertEqual(payment.amount, Decimal("50.00"))
        _, kwargs = mock_request.call_args
        self.assertEqual(kwargs["json"]["amount"], "50.00")

    @patch("payments.services_btcpay.btcpay_request")
    def test_explicit_zero_amount_raises_before_network(self, mock_request: MagicMock) -> None:
        order = self._order(total="50.00")

        with self.assertRaises(ValueError):
            BtcpayService(self.tenant).create_invoice(
                order, redirect_url="https://shop.example.nl/status/x/", amount=Decimal("0.00")
            )

        mock_request.assert_not_called()
        self.assertFalse(Payment.objects.filter(order=order).exists())


class BtcpayHealthCheckTests(_BtcpayTestBase):
    """health_ok: True/False + per-tenant cache (~120s TTL)."""

    @patch("payments.services_btcpay.btcpay_request")
    def test_health_ok_true_when_synchronized(self, mock_request: MagicMock) -> None:
        mock_request.return_value = _mock_response(200, {"synchronized": True})
        self.assertTrue(BtcpayService(self.tenant).health_ok())

    @patch("payments.services_btcpay.btcpay_request")
    def test_health_ok_false_when_not_synchronized(self, mock_request: MagicMock) -> None:
        """Node online maar niet synced = niet betrouwbaar = False (fail-closed)."""
        mock_request.return_value = _mock_response(200, {"synchronized": False})
        self.assertFalse(BtcpayService(self.tenant).health_ok())

    @patch("payments.services_btcpay.btcpay_request")
    def test_health_ok_false_when_unreachable(self, mock_request: MagicMock) -> None:
        mock_request.side_effect = requests.ConnectionError("refused")
        self.assertFalse(BtcpayService(self.tenant).health_ok())

    @patch("payments.services_btcpay.btcpay_request")
    def test_health_cached_second_call_skips_network(self, mock_request: MagicMock) -> None:
        mock_request.return_value = _mock_response(200, {"synchronized": True})
        service = BtcpayService(self.tenant)
        self.assertTrue(service.health_ok())
        self.assertTrue(service.health_ok())
        self.assertEqual(mock_request.call_count, 1)

    @patch("payments.services_btcpay.btcpay_request")
    def test_health_false_also_cached(self, mock_request: MagicMock) -> None:
        """Ook een fail wordt gecachet: geen hammering op een zieke node."""
        mock_request.side_effect = requests.ConnectionError("refused")
        service = BtcpayService(self.tenant)
        self.assertFalse(service.health_ok())
        self.assertFalse(service.health_ok())
        self.assertEqual(mock_request.call_count, 1)


class VerifyBtcpayCredentialsTests(MadeFlowTestCase):
    """verify_btcpay_credentials: fail-closed, lichte GET op de store (COMMIT_3)."""

    @patch("payments.services_btcpay.btcpay_request")
    def test_ok_response_is_true(self, mock_request: MagicMock) -> None:
        mock_request.return_value = _mock_response(200, {"id": "store123"})
        self.assertTrue(
            verify_btcpay_credentials("https://btcpay.example.nl", "store123", "token_abc")
        )
        # Scope-borging (e2e-vondst 23 jul 2026): verifieer tegen de
        # invoice-lijst (canviewinvoices), NIET tegen GET /stores/{id} dat
        # canviewstoresettings eist en een invoice-scoped key zou afkeuren.
        self.assertIn("/api/v1/stores/store123/invoices", mock_request.call_args[0][1])

    @patch("payments.services_btcpay.btcpay_request")
    def test_error_response_is_false(self, mock_request: MagicMock) -> None:
        mock_request.return_value = _mock_response(403)
        self.assertFalse(verify_btcpay_credentials("https://btcpay.example.nl", "store123", "fout"))

    @patch("payments.services_btcpay.btcpay_request")
    def test_network_error_is_false(self, mock_request: MagicMock) -> None:
        mock_request.side_effect = requests.ConnectionError("refused")
        self.assertFalse(
            verify_btcpay_credentials("https://btcpay.example.nl", "store123", "token_abc")
        )

    def test_empty_values_false_without_network(self) -> None:
        self.assertFalse(verify_btcpay_credentials("", "", ""))

    @patch("payments.btcpay_transport._send_once")
    def test_private_server_is_false_before_http(self, send: MagicMock) -> None:
        self.assertFalse(verify_btcpay_credentials("https://127.0.0.1", "store123", "key"))
        send.assert_not_called()

    @patch("payments.services_btcpay.btcpay_request")
    def test_path_like_store_is_false_before_http(self, send: MagicMock) -> None:
        self.assertFalse(verify_btcpay_credentials("https://btcpay.example.nl", "../admin", "key"))
        send.assert_not_called()


class BtcpayRequestSecurityTests(_BtcpayTestBase):
    """De service vertaalt policyfouten zonder doel of secret te loggen."""

    def test_private_server_is_rejected_without_http(self) -> None:
        settings_obj = self.tenant.payment_settings
        settings_obj.btcpay_server_url = "https://127.0.0.1"
        settings_obj.save(update_fields=["btcpay_server_url"])

        with self.assertRaises(BtcpayError):
            BtcpayService(self.tenant).get_invoice("inv123")

    @patch("payments.services_btcpay.btcpay_request")
    def test_transport_exception_log_omits_secret_and_full_url(self, send: MagicMock) -> None:
        send.side_effect = requests.ConnectionError(
            "https://user:secret@btcpay.example.nl/api?token=zeergeheim"
        )

        with self.assertLogs("payments.services_btcpay", level="WARNING") as logs:
            with self.assertRaises(BtcpayError):
                BtcpayService(self.tenant).get_invoice("inv123")

        output = " ".join(logs.output)
        self.assertNotIn("zeergeheim", output)
        self.assertNotIn("user:secret", output)
        self.assertNotIn("btcpay.example.nl", output)
