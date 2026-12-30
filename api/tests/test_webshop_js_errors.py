"""Tests voor het ``/api/js-errors/`` endpoint en bijhorende serializer.

Per CLAUDE.md: elke nieuwe serializer krijgt in dezelfde commit een
dedicated valid+invalid test. Daarnaast smoke-tests op de view zelf
(204 voor zowel valid als invalid payload, 405 voor GET, geen DB-schrijf).
"""

from __future__ import annotations

import logging

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from api.serializers.webshop_js_errors import JsErrorSerializer


class JsErrorSerializerTest(TestCase):
    """Dedicated valid+invalid tests voor JsErrorSerializer."""

    def test_valid_minimal_payload(self) -> None:
        """Alleen ``message`` is verplicht; rest krijgt defaults."""
        s = JsErrorSerializer(data={"message": "Boom"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["message"], "Boom")
        self.assertEqual(s.validated_data["type"], "error")
        self.assertEqual(s.validated_data["lineno"], 0)
        self.assertEqual(s.validated_data["source"], "")

    def test_valid_full_payload(self) -> None:
        """Volledige payload met alle optionele velden parseert correct."""
        s = JsErrorSerializer(
            data={
                "type": "rejection",
                "message": "Cannot read property of undefined",
                "source": "https://example.com/static/app.js",
                "lineno": 42,
                "colno": 7,
                "stack": "TypeError: foo\n  at bar.js:1",
                "url": "https://example.com/checkout/",
                "ua": "Mozilla/5.0 (...)",
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["lineno"], 42)
        self.assertEqual(s.validated_data["type"], "rejection")

    def test_invalid_missing_message(self) -> None:
        """Zonder ``message`` faalt validatie."""
        s = JsErrorSerializer(data={"source": "app.js"})
        self.assertFalse(s.is_valid())
        self.assertIn("message", s.errors)

    def test_invalid_blank_message(self) -> None:
        """Lege string als ``message`` is niet toegestaan."""
        s = JsErrorSerializer(data={"message": ""})
        self.assertFalse(s.is_valid())
        self.assertIn("message", s.errors)

    def test_invalid_oversized_message(self) -> None:
        """Message langer dan 500 chars wordt afgewezen."""
        s = JsErrorSerializer(data={"message": "x" * 501})
        self.assertFalse(s.is_valid())
        self.assertIn("message", s.errors)


@override_settings(RATELIMIT_ENABLE=False)
class JsErrorViewTest(TestCase):
    """Smoke-tests op het ``/api/js-errors/`` endpoint."""

    URL = "/api/js-errors/"

    def setUp(self) -> None:
        self.client = APIClient()

    def test_post_valid_returns_204(self) -> None:
        resp = self.client.post(self.URL, {"message": "Boom"}, format="json")
        self.assertEqual(resp.status_code, 204)

    def test_post_invalid_also_returns_204(self) -> None:
        """Client mag nooit zichtbaar falen op een crash-rapport."""
        resp = self.client.post(self.URL, {"source": "no-message.js"}, format="json")
        self.assertEqual(resp.status_code, 204)

    def test_get_not_allowed(self) -> None:
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, 405)

    def test_valid_payload_logged(self) -> None:
        """Een geldige payload genereert een ``js_error`` log-entry met context."""
        with self.assertLogs("api.views.webshop_js_errors", level=logging.WARNING) as cm:
            resp = self.client.post(
                self.URL,
                {"message": "TypeError", "type": "error", "source": "app.js"},
                format="json",
            )
        self.assertEqual(resp.status_code, 204)
        self.assertEqual(len(cm.records), 1)
        record = cm.records[0]
        self.assertEqual(record.getMessage(), "js_error")
        # Dynamic attributes set via ``extra`` dict in core.logging.
        self.assertEqual(record.js_message, "TypeError")  # type: ignore[attr-defined]
        self.assertEqual(record.error_type, "error")  # type: ignore[attr-defined]
        self.assertEqual(record.source, "app.js")  # type: ignore[attr-defined]
