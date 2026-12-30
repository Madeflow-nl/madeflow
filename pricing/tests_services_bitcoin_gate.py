"""Directe tests op de bitcoin-poort ``bitcoin_gate_open``.

De poort was privé zolang alleen de checkout-cascade hem gebruikte; sinds de
factuur-betaalpagina hem ook aanroept is hij publiek, en dus een eigen contract:
drie voorwaarden, elk ontbrekend stuk sluit de poort (fail-closed).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.core.cache import cache

from core.test_base import MadeFlowTestCase
from payments.models import TenantPaymentSettings
from pricing.services import bitcoin_configured, bitcoin_gate_open

_HEALTH = "payments.services_btcpay.BtcpayService.health_ok"


class BitcoinGateOpenTests(MadeFlowTestCase):
    """Vlag + complete koppeling + gezonde node, alle drie of niets."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()  # de health-cache mag niet lekken tussen tests

    def _configure_btcpay(self) -> None:
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()

    def _enable_flag(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])

    @patch(_HEALTH, return_value=True)
    def test_open_bij_vlag_config_en_gezonde_node(self, _health: MagicMock) -> None:
        self._enable_flag()
        self._configure_btcpay()
        self.assertTrue(bitcoin_gate_open(self.tenant))

    @patch(_HEALTH, return_value=True)
    def test_dicht_zonder_feature_vlag(self, _health: MagicMock) -> None:
        self._configure_btcpay()
        self.assertFalse(bitcoin_gate_open(self.tenant))

    def test_dicht_zonder_complete_koppeling(self) -> None:
        """Halve koppeling is geen koppeling; er wordt niet eens gepingd."""
        self._enable_flag()
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.save()

        self.assertFalse(bitcoin_gate_open(self.tenant))

    @patch(_HEALTH, return_value=False)
    def test_dicht_bij_zieke_node(self, _health: MagicMock) -> None:
        self._enable_flag()
        self._configure_btcpay()
        self.assertFalse(bitcoin_gate_open(self.tenant))


class BitcoinConfiguredTests(MadeFlowTestCase):
    """De poort zonder node-ping: mag de mail-worker en de PDF-cron gebruiken."""

    def _configure_btcpay(self) -> None:
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()

    def test_true_bij_vlag_en_complete_koppeling(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        self._configure_btcpay()

        self.assertTrue(bitcoin_configured(self.tenant))

    def test_false_zonder_vlag(self) -> None:
        self._configure_btcpay()

        self.assertFalse(bitcoin_configured(self.tenant))

    def test_raakt_de_node_niet_aan(self) -> None:
        """Geen netwerk: dat is precies waarom deze variant bestaat."""
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        self._configure_btcpay()

        with patch(_HEALTH) as mock_health:
            result = bitcoin_configured(self.tenant)

        mock_health.assert_not_called()
        self.assertTrue(result)
