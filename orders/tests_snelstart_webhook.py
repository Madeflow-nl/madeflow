"""Tests voor het inkomende SnelStart lifecycle-webhook-endpoint (accept-all stub).

View-laag: status-matrix (happy 200, method 405, oversized 413, lege body).
Echte event-verwerking volgt in een latere commit; deze stub logt + 200't alleen.
"""

from __future__ import annotations

import json

from django.http import HttpResponse
from django.test import Client, TestCase, override_settings

WEBHOOK_PATH = "/webhooks/snelstart/lifecycle/"


def _post_landing(
    client: Client, body: bytes | str, content_type: str = "application/json"
) -> HttpResponse:
    """POST naar de landing-host (madeflow.nl), simuleert cross-domain."""
    resp = client.post(
        WEBHOOK_PATH,
        data=body,
        content_type=content_type,
        HTTP_HOST="madeflow.nl",
    )
    return resp  # type: ignore[return-value]


@override_settings(ALLOWED_HOSTS=["*"], MADEFLOW_DOMAIN="madeflow.nl")
class SnelstartLifecycleWebhookTests(TestCase):
    """Status-matrix voor de accept-all lifecycle-stub."""

    def setUp(self) -> None:
        self.anon = Client()

    def test_post_with_valid_json_returns_200_and_received_at(self) -> None:
        body = json.dumps({"event": "test", "tenant": "molenhoek"})
        resp = _post_landing(self.anon, body)

        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["status"], "received")
        self.assertIn("received_at", data)
        self.assertTrue(data["received_at"].endswith("+00:00"))

    def test_post_with_empty_body_returns_200_no_crash(self) -> None:
        resp = _post_landing(self.anon, b"")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(json.loads(resp.content)["status"], "received")

    def test_post_with_non_json_body_returns_200(self) -> None:
        """Accept-all: we parsen de body niet, dus tekst-body crasht niet."""
        resp = _post_landing(self.anon, b"not json at all", content_type="text/plain")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(json.loads(resp.content)["status"], "received")

    def test_get_returns_405(self) -> None:
        resp = self.anon.get(WEBHOOK_PATH, HTTP_HOST="madeflow.nl")

        self.assertEqual(resp.status_code, 405)

    def test_oversized_body_returns_413(self) -> None:
        oversized = b"x" * (1_048_576 + 1)
        resp = _post_landing(self.anon, oversized, content_type="application/octet-stream")

        self.assertEqual(resp.status_code, 413)
        self.assertEqual(json.loads(resp.content)["status"], "payload_too_large")

    def test_response_is_application_json(self) -> None:
        resp = _post_landing(self.anon, b"{}")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/json")
