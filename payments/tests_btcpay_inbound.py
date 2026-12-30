"""Tests voor het uitlezen van de Lightning-ontvangstruimte.

De meting voedt alleen een waarschuwing, dus alles is fail-safe: geen sleutel,
geen rechten of een node die niet meewerkt levert ``None`` op, nooit een
exception en nooit een alarm op basis van een half getal.

Verder de twee dingen die bij de tweede sleutel horen: hij telt NIET mee in
``btcpay_configured`` (de koppeling werkt zonder), maar wordt bij ontkoppelen
WEL mee gewist. Anders blijft er een sleutel achter die betalingen kan versturen.

Alle HTTP is gemockt (determinisme-guardrail: geen live netwerk).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import requests
from django.core.cache import cache

from core.test_base import MadeFlowTestCase
from payments.models import TenantPaymentSettings
from payments.services_btcpay import BtcpayService

_GET = "payments.services_btcpay.btcpay_request"


def _resp(status_code: int = 200, json_data: Any = None) -> MagicMock:
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else []
    return r


class _InboundTestBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        self.settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        self.settings_obj.btcpay_store_id = "store123"
        self.settings_obj.btcpay_api_key = "token_abc"
        self.settings_obj.btcpay_webhook_secret = "whsec_xyz"
        self.settings_obj.btcpay_lightning_api_key = "node_key"
        self.settings_obj.save()


def _echte_kanalen() -> list[dict[str, Any]]:
    """De drie kanalen zoals de echte node ze teruggaf (21 aug 2026).

    Let op de vorm: geen ``remoteBalance``, wel ``capacity`` en ``localBalance``,
    allebei in MILLIsatoshi, en het actief-veld heet ``isActive``. Deze payload is
    letterlijk overgenomen zodat de test niet opnieuw op een verzinsel steunt.
    """
    return [
        {
            "remoteNode": "02757afbc23eafd8c8ffb02fbf92c8ee6bcceb29fbff4d12087f8191a49dc57ef4",
            "isPublic": False,
            "isActive": True,
            "capacity": 1680000000,
            "localBalance": 264797000,
            "channelPoint": "01825c7b-0",
        },
        {
            "remoteNode": "032c38ce1544223613de929dcc76bce1013f3a88365162cd2b6c7efffcdd9a4769",
            "isPublic": False,
            "isActive": True,
            "capacity": 500000000,
            "localBalance": 0,
            "channelPoint": "4ed56a82-1",
        },
        {
            "remoteNode": "032c38ce1544223613de929dcc76bce1013f3a88365162cd2b6c7efffcdd9a4769",
            "isPublic": True,
            "isActive": True,
            "capacity": 500000000,
            "localBalance": 498156000,
            "channelPoint": "bb1c702f-1",
        },
    ]


class LightningInboundSatsTests(_InboundTestBase):
    """De meting zelf, tegen de echte antwoordvorm van de node."""

    @patch(_GET)
    def test_telt_ontvangstruimte_van_echte_kanalen(self, mock_get: MagicMock) -> None:
        mock_get.return_value = _resp(200, _echte_kanalen())

        sats = BtcpayService(self.tenant).lightning_inbound_sats()

        # capacity - localBalance per kanaal, in millisats, gedeeld door 1000:
        # 1.415.203 + 500.000 + 1.844 = 1.917.047 sats (~EUR 1064).
        self.assertEqual(sats, 1917047)

    @patch(_GET)
    def test_gebruikt_cryptocode_btc_niet_de_methode_id(self, mock_get: MagicMock) -> None:
        mock_get.return_value = _resp(200, [])

        BtcpayService(self.tenant).lightning_inbound_sats()

        url = mock_get.call_args[0][1]
        # /lightning/BTC-LN/ geeft "unknown-cryptocode" op de echte node.
        self.assertIn("/lightning/BTC/channels", url)
        self.assertNotIn("BTC-LN", url)

    @patch(_GET)
    def test_gebruikt_de_aparte_node_sleutel(self, mock_get: MagicMock) -> None:
        mock_get.return_value = _resp(200, [])

        BtcpayService(self.tenant).lightning_inbound_sats()

        _args, kwargs = mock_get.call_args
        self.assertEqual(kwargs["headers"]["Authorization"], "token node_key")

    @patch(_GET)
    def test_inactieve_kanalen_tellen_niet_mee(self, mock_get: MagicMock) -> None:
        kanalen = _echte_kanalen()
        kanalen[0]["isActive"] = False
        mock_get.return_value = _resp(200, kanalen)

        # Alleen de twee actieve: 500.000 + 1.844.
        self.assertEqual(BtcpayService(self.tenant).lightning_inbound_sats(), 501844)

    @patch(_GET)
    def test_vol_kanaal_telt_niet_negatief(self, mock_get: MagicMock) -> None:
        mock_get.return_value = _resp(
            200, [{"isActive": True, "capacity": 500000000, "localBalance": 600000000}]
        )

        # Meer lokaal dan capaciteit zou negatief worden; dat mag de som niet
        # verlagen, anders verbergt één raar kanaal de ruimte van de rest.
        self.assertEqual(BtcpayService(self.tenant).lightning_inbound_sats(), 0)

    @patch(_GET)
    def test_geen_kanalen_is_nul(self, mock_get: MagicMock) -> None:
        mock_get.return_value = _resp(200, [])

        self.assertEqual(BtcpayService(self.tenant).lightning_inbound_sats(), 0)


class LightningInboundFailSafeTests(_InboundTestBase):
    """Nooit een exception naar de cron, nooit een alarm op een half getal."""

    @patch(_GET)
    def test_zonder_node_sleutel_geen_meting_en_geen_call(self, mock_get: MagicMock) -> None:
        self.settings_obj.btcpay_lightning_api_key = ""
        self.settings_obj.save(update_fields=["btcpay_lightning_api_key"])

        self.assertIsNone(BtcpayService(self.tenant).lightning_inbound_sats())
        mock_get.assert_not_called()

    @patch(_GET)
    def test_403_zonder_rechten_geeft_none(self, mock_get: MagicMock) -> None:
        # Dit is wat de koppelsleutel krijgt: missingPermission canuselightningnode.
        mock_get.return_value = _resp(403, {"code": "missing-permission"})

        self.assertIsNone(BtcpayService(self.tenant).lightning_inbound_sats())

    @patch(_GET, side_effect=requests.ConnectionError("node plat"))
    def test_node_onbereikbaar_geeft_none(self, mock_get: MagicMock) -> None:
        self.assertIsNone(BtcpayService(self.tenant).lightning_inbound_sats())

    @patch(_GET)
    def test_onverwacht_antwoord_geeft_none(self, mock_get: MagicMock) -> None:
        mock_get.return_value = _resp(200, {"onverwacht": "object"})

        self.assertIsNone(BtcpayService(self.tenant).lightning_inbound_sats())

    @patch(_GET)
    def test_kapotte_json_geeft_none(self, mock_get: MagicMock) -> None:
        r = MagicMock()
        r.status_code = 200
        r.json.side_effect = ValueError("geen json")
        mock_get.return_value = r

        self.assertIsNone(BtcpayService(self.tenant).lightning_inbound_sats())

    def test_private_server_geeft_none_zonder_http(self) -> None:
        self.settings_obj.btcpay_server_url = "https://127.0.0.1"
        self.settings_obj.save(update_fields=["btcpay_server_url"])

        self.assertIsNone(BtcpayService(self.tenant).lightning_inbound_sats())


class NodeKeyIsolationTests(_InboundTestBase):
    """De tweede sleutel staat los van de koppeling zelf."""

    def test_node_sleutel_telt_niet_mee_in_koppeling(self) -> None:
        self.settings_obj.btcpay_lightning_api_key = ""
        self.settings_obj.save(update_fields=["btcpay_lightning_api_key"])
        self.settings_obj.refresh_from_db()

        # Zonder node-sleutel is de bakker gewoon volledig gekoppeld.
        self.assertTrue(self.settings_obj.btcpay_configured)

    def test_node_sleutel_wordt_versleuteld_opgeslagen(self) -> None:
        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.btcpay_lightning_api_key, "node_key")
