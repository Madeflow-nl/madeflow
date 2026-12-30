"""Tests: de webhook van Exact als luisterpost (COMMIT_16a)."""

from __future__ import annotations

import hashlib
import hmac
import json

from django.http import HttpResponse
from django.test import Client, SimpleTestCase, override_settings

from core.test_base import MadeFlowTestCase
from orders.services.providers import exact_webhooks

PATH = exact_webhooks.EXACT_WEBHOOK_PATH
GEHEIM = "test-geheim"  # noqa: S105  test-fixture, geen echt geheim
CONTENT = (
    '{"Topic":"SalesEntries","ClientId":"x","Division":4645653,'
    '"Action":"Update","Key":"e7bf5cc0-0000-4000-8000-000000000001"}'
)


def _signed(content: str = CONTENT, secret: str = GEHEIM) -> str:
    code = hmac.new(secret.encode(), content.encode(), hashlib.sha256).hexdigest().upper()
    return f'{{"Content":{content},"HashCode":"{code}"}}'


def _post(body: str) -> HttpResponse:
    resp = Client().post(PATH, data=body, content_type="application/json", HTTP_HOST="madeflow.nl")
    return resp  # type: ignore[return-value]


class VerifyTests(SimpleTestCase):
    def test_juiste_handtekening(self) -> None:
        body = _signed()
        code = json.loads(body)["HashCode"]
        self.assertTrue(exact_webhooks.verify(body, code, GEHEIM))

    def test_handtekening_van_een_ander_geheim(self) -> None:
        body = _signed(secret="ander")
        self.assertFalse(exact_webhooks.verify(body, json.loads(body)["HashCode"], GEHEIM))

    def test_gewijzigde_inhoud(self) -> None:
        body = _signed().replace("Update", "Delete")
        self.assertFalse(exact_webhooks.verify(body, json.loads(body)["HashCode"], GEHEIM))

    def test_ruwe_content_met_accolade_in_een_tekst(self) -> None:
        content = '{"Topic":"SalesEntries","Key":"a}b","Action":"Update"}'
        self.assertEqual(exact_webhooks.raw_content(_signed(content)), content)

    def test_zonder_geheim_nooit_geldig(self) -> None:
        body = _signed()
        self.assertFalse(exact_webhooks.verify(body, json.loads(body)["HashCode"], ""))


@override_settings(ALLOWED_HOSTS=["*"], MADEFLOW_DOMAIN="madeflow.nl", EXACT_WEBHOOK_SECRET=GEHEIM)
class WebhookViewTests(MadeFlowTestCase):
    def test_aanmelding_krijgt_200(self) -> None:
        self.assertEqual(_post("").status_code, 200)
        self.assertEqual(_post("{}").status_code, 200)

    def test_geldige_melding_krijgt_200_en_logt_zonder_inhoud(self) -> None:
        with self.assertLogs("orders.views.exact_webhook", level="INFO") as logs:
            self.assertEqual(_post(_signed()).status_code, 200)
        regel = "\n".join(logs.output)
        self.assertIn("exact_webhook_received", regel)
        self.assertNotIn("e7bf5cc0", regel)

    def test_nagemaakte_melding_krijgt_401(self) -> None:
        body = json.dumps({"Content": json.loads(CONTENT), "HashCode": "AB" * 32})
        self.assertEqual(_post(body).status_code, 401)
        self.assertEqual(_post(_signed(secret="andere-app")).status_code, 401)

    def test_te_grote_body_wordt_geweigerd(self) -> None:
        self.assertEqual(_post("x" * (exact_webhooks.MAX_BODY_BYTES + 1)).status_code, 413)

    def test_herhaalde_melding_blijft_200(self) -> None:
        self.assertEqual(_post(_signed()).status_code, 200)
        self.assertEqual(_post(_signed()).status_code, 200)

    @override_settings(EXACT_WEBHOOK_SECRET="")
    def test_zonder_geheim_staat_de_route_uit(self) -> None:
        self.assertEqual(_post("").status_code, 404)
        self.assertEqual(_post(_signed()).status_code, 404)
