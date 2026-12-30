"""Tests voor "Opnieuw betalen" met bitcoin als tweede keuze.

Wat dit oplost: een klant die met bitcoin afrekende en strandde, kreeg bij
"Opnieuw betalen" onvoorwaardelijk iDEAL. De enige weg terug naar bitcoin was de
hele bestelling opnieuw plaatsen.

Bewust een KEUZE en geen herhaling van de eerdere methode: faalde bitcoin
(bijvoorbeeld doordat Lightning stukliep), dan wil de klant juist kunnen
uitwijken naar iDEAL. Daarom staan beide knoppen er, en bepaalt de server bij de
klik opnieuw wat mag.

Alle externe calls zijn gemockt (determinisme-guardrail: geen live netwerk).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order
from payments.models import TenantPaymentSettings
from payments.services_btcpay import BtcpayError

_BTC_SERVICE = "shop.views.status.BtcpayService"
_MOLLIE_SERVICE = "shop.views.status.PaymentService"


class _RetryTestBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="RETRY-BTC-1",
            order_date=timezone.now(),
            total=Decimal("15.00"),
            total_tax=Decimal("1.35"),
            status="failed",
            tracking_token=uuid.uuid4(),
        )
        self.url = f"/betaling/opnieuw/{self.order.tracking_token}/"

    def _enable_bitcoin(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()
        self.price_category.allowed_payment_methods = ["mollie", "bitcoin"]
        self.price_category.save(update_fields=["allowed_payment_methods"])


class PaymentRetryBitcoinTests(_RetryTestBase):
    """De bitcoin-tak van het retry-pad."""

    @patch("pricing.services.bitcoin_gate_open", return_value=True)
    @patch(_BTC_SERVICE)
    def test_bitcoin_keuze_start_btcpay_betaling(
        self, mock_btc: MagicMock, mock_gate: MagicMock
    ) -> None:
        self._enable_bitcoin()
        mock_btc.return_value.create_invoice.return_value = (
            MagicMock(),
            "https://btcpay.example.nl/i/abc",
        )

        resp = self.client.post(self.url, {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        # Doorstuurpagina op de eigen host, geen 302 (CSP form-action 'self').
        self.assertContains(resp, "btcpay.example.nl/i/abc")
        mock_btc.return_value.create_invoice.assert_called_once()

    @patch("pricing.services.bitcoin_gate_open", return_value=True)
    @patch(_MOLLIE_SERVICE)
    def test_mollie_keuze_blijft_werken(self, mock_mollie: MagicMock, mock_gate: MagicMock) -> None:
        self._enable_bitcoin()
        mock_mollie.return_value.create_payment.return_value = (
            MagicMock(),
            "https://checkout.mollie.test/x",
        )

        resp = self.client.post(self.url, {"method": "mollie"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "checkout.mollie.test/x")

    @patch(_MOLLIE_SERVICE)
    def test_post_zonder_methode_valt_terug_op_mollie(self, mock_mollie: MagicMock) -> None:
        mock_mollie.return_value.create_payment.return_value = (
            MagicMock(),
            "https://checkout.mollie.test/x",
        )

        # Een oudere knop of een mail uit de wachtrij stuurt geen methode mee.
        resp = self.client.post(self.url, {}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        mock_mollie.return_value.create_payment.assert_called_once()


class PaymentRetryBitcoinGateTests(_RetryTestBase):
    """Fail-closed: alleen wat NU openstaat."""

    @patch(_BTC_SERVICE)
    def test_bitcoin_kiezen_terwijl_het_uitstaat_wordt_geweigerd(self, mock_btc: MagicMock) -> None:
        # bitcoin_enabled staat uit op deze tenant.
        resp = self.client.post(self.url, {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 400)
        mock_btc.assert_not_called()

    @patch("pricing.services.bitcoin_gate_open", return_value=False)
    @patch(_BTC_SERVICE)
    def test_platte_node_weigert_de_bitcoin_keuze(
        self, mock_btc: MagicMock, mock_gate: MagicMock
    ) -> None:
        self._enable_bitcoin()

        # Tabblad van gisteren: de knop stond er, de node ligt nu plat.
        resp = self.client.post(self.url, {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 400)
        mock_btc.assert_not_called()

    @patch("pricing.services.bitcoin_gate_open", return_value=True)
    @patch(_BTC_SERVICE)
    def test_node_fout_geeft_nette_pagina_geen_dode_knop(
        self, mock_btc: MagicMock, mock_gate: MagicMock
    ) -> None:
        self._enable_bitcoin()
        mock_btc.return_value.create_invoice.side_effect = BtcpayError("node plat")

        resp = self.client.post(self.url, {"method": "bitcoin"}, HTTP_HOST=self.TENANT_DOMAIN)

        # Lege checkout-URL levert de bestaande fail-closed 502, geen 200 met een
        # knop die nergens heen gaat.
        self.assertEqual(resp.status_code, 502)

    def test_afgeronde_order_blijft_geweigerd(self) -> None:
        self.order.status = "completed"
        self.order.save(update_fields=["status"])

        resp = self.client.post(self.url, {"method": "mollie"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 302)


class PaymentRetryButtonVisibilityTests(_RetryTestBase):
    """De tweede knop staat er alleen als bitcoin echt openstaat."""

    @patch("pricing.services.bitcoin_gate_open", return_value=True)
    def test_knop_zichtbaar_met_bitcoin(self, mock_gate: MagicMock) -> None:
        self._enable_bitcoin()

        resp = self.client.get(
            f"/betaling/mislukt/{self.order.tracking_token}/", HTTP_HOST=self.TENANT_DOMAIN
        )

        self.assertContains(resp, "Betalen met Bitcoin")

    def test_knop_weg_zonder_bitcoin(self) -> None:
        resp = self.client.get(
            f"/betaling/mislukt/{self.order.tracking_token}/", HTTP_HOST=self.TENANT_DOMAIN
        )

        self.assertNotContains(resp, "Betalen met Bitcoin")
