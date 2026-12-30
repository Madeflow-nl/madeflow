"""Botcontrole (Turnstile): weigering is te verklaren en de webshop kan herstellen.

Aanleiding: een klant kreeg op 5 okt 2026 een 403 op de bestelling, zag een Engelse
melding en dacht dat de bestelling geplaatst was. De reden van de weigering stond
nergens in de log.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import requests
from django.test import override_settings

from api.tests._base import OrderCreateEndpointTestBase
from api.turnstile import TURNSTILE_FAILED_CODE, TURNSTILE_FAILED_MESSAGE, verify_turnstile
from core.test_base import MadeFlowTestCase
from orders.models import Order


def _cloudflare_answer(payload: dict[str, object]) -> MagicMock:
    response = MagicMock()
    response.json.return_value = payload
    return response


@override_settings(TURNSTILE_SECRET_KEY="test-secret")
class VerifyTurnstileTests(MadeFlowTestCase):
    def test_geldig_token_wordt_geaccepteerd(self) -> None:
        with patch(
            "api.turnstile.requests.post", return_value=_cloudflare_answer({"success": True})
        ):
            self.assertTrue(verify_turnstile("token"))

    def test_afwijzing_logt_de_reden_van_cloudflare(self) -> None:
        answer = _cloudflare_answer({"success": False, "error-codes": ["timeout-or-duplicate"]})
        with (
            patch("api.turnstile.requests.post", return_value=answer),
            patch("api.turnstile.logger") as logger,
        ):
            self.assertFalse(verify_turnstile("token"))
        logger.warning.assert_called_once_with("turnstile_rejected", reason="timeout-or-duplicate")

    def test_ontbrekend_token_logt_de_reden(self) -> None:
        with patch("api.turnstile.logger") as logger:
            self.assertFalse(verify_turnstile(""))
        logger.warning.assert_called_once_with("turnstile_rejected", reason="missing-token")

    def test_netwerkfout_blijft_fail_closed(self) -> None:
        with patch("api.turnstile.requests.post", side_effect=requests.Timeout):
            self.assertFalse(verify_turnstile("token"))

    @override_settings(TURNSTILE_SECRET_KEY="")
    def test_zonder_sleutel_geen_controle(self) -> None:
        self.assertTrue(verify_turnstile(""))


@patch("api.views.webshop_order.verify_turnstile", return_value=False)
class OrderCreateTurnstileRejectedTests(OrderCreateEndpointTestBase):
    def test_weigering_geeft_nederlandse_zin_en_herkenbare_code(
        self, mock_turnstile: MagicMock
    ) -> None:
        response = self.client.post("/api/orders/", self._pickup_order_data(), format="json")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], TURNSTILE_FAILED_CODE)
        self.assertEqual(response.json()["error"], TURNSTILE_FAILED_MESSAGE)
        self.assertIn("niet geplaatst", response.json()["error"])
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())
