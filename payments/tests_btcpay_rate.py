"""BTC/EUR-koers per tenant via de eigen BTCPay-store: gecachet en fail-closed (geen netwerk)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

import requests
from django.core.cache import cache

from core.test_base import TwoTenantTestCase
from payments.btcpay_rate import eur_rate
from payments.models import TenantPaymentSettings

TRANSPORT = "payments.services_btcpay.btcpay_request"


def _response(json_data: Any, status_code: int = 200) -> MagicMock:
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = json_data
    return response


def _rates(rate: Any, errors: list[str] | None = None) -> list[dict[str, Any]]:
    return [{"currencyPair": "BTC_EUR", "errors": errors or [], "rate": rate}]


class EurRateTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        for tenant, store in ((self.tenant, "storeA"), (self.other_tenant, "storeB")):
            settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=tenant)
            settings_obj.btcpay_server_url = "https://btcpay.example.nl"
            settings_obj.btcpay_store_id = store
            settings_obj.btcpay_api_key = "token_abc"
            settings_obj.btcpay_webhook_secret = "whsec_xyz"
            settings_obj.save()
            tenant.refresh_from_db()

    def tearDown(self) -> None:
        cache.clear()
        super().tearDown()

    @patch(TRANSPORT)
    def test_valid_rate_is_returned_and_cached(self, transport: MagicMock) -> None:
        transport.return_value = _response(_rates("89123.45"))
        self.assertEqual(eur_rate(self.tenant), Decimal("89123.45"))
        self.assertEqual(eur_rate(self.tenant), Decimal("89123.45"))
        self.assertEqual(transport.call_count, 1)
        method, url = transport.call_args.args
        self.assertEqual(method, "GET")
        self.assertTrue(url.endswith("/api/rates?storeId=storeA&currencyPairs=BTC_EUR"))
        self.assertEqual(transport.call_args.kwargs["timeout"], 3)

    @patch(TRANSPORT)
    def test_failures_give_none_and_are_cached_briefly(self, transport: MagicMock) -> None:
        bad: dict[str, Any] = {
            "timeout": requests.Timeout(),
            "http_500": _response({}, status_code=500),
            "forbidden": _response({}, status_code=403),
            "empty": _response([]),
            "zero": _response(_rates("0")),
            "negative": _response(_rates("-1")),
            "text": _response(_rates("veel")),
            "nan": _response(_rates("NaN")),
            "huge": _response(_rates("1e12")),
            "errors": _response(_rates("89000", errors=["no rate source"])),
            "other_pair": _response([{"currencyPair": "BTC_USD", "errors": [], "rate": "1"}]),
            "object": _response({"rate": "89000"}),
        }
        for name, outcome in bad.items():
            with self.subTest(name), patch("payments.btcpay_rate.cache.set") as cache_set:
                cache.clear()
                transport.reset_mock()
                transport.side_effect = outcome if isinstance(outcome, Exception) else None
                transport.return_value = outcome
                self.assertIsNone(eur_rate(self.tenant))
                self.assertEqual(cache_set.call_args.args[2], 10)

    @patch(TRANSPORT)
    def test_cached_failure_skips_the_node(self, transport: MagicMock) -> None:
        transport.side_effect = requests.Timeout()
        self.assertIsNone(eur_rate(self.tenant))
        self.assertIsNone(eur_rate(self.tenant))
        self.assertEqual(transport.call_count, 1)

    @patch(TRANSPORT)
    def test_tenant_without_btcpay_gives_none_without_http(self, transport: MagicMock) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(btcpay_store_id="")
        self.tenant.refresh_from_db()
        self.assertIsNone(eur_rate(self.tenant))
        transport.assert_not_called()

    @patch(TRANSPORT)
    def test_each_tenant_has_its_own_rate(self, transport: MagicMock) -> None:
        transport.side_effect = [_response(_rates("80000")), _response(_rates("90000"))]
        self.assertEqual(eur_rate(self.tenant), Decimal("80000"))
        self.assertEqual(eur_rate(self.other_tenant), Decimal("90000"))
        self.assertEqual(eur_rate(self.tenant), Decimal("80000"))
        urls = [call.args[1] for call in transport.call_args_list]
        self.assertIn("storeId=storeA&", urls[0])
        self.assertIn("storeId=storeB&", urls[1])

    @patch(TRANSPORT)
    def test_long_cross_rate_is_normalised_to_eight_decimals(self, transport: MagicMock) -> None:
        """Koude blik 17 nov (3): een kruiskoers met veel decimalen past in de verzilvering."""
        transport.return_value = _response(_rates("91234.567890123456789012345"))
        self.assertEqual(eur_rate(self.tenant), Decimal("91234.56789012"))
        # Uit de cache precies dezelfde waarde.
        self.assertEqual(eur_rate(self.tenant), Decimal("91234.56789012"))
        self.assertEqual(transport.call_count, 1)
