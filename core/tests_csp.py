"""Tests voor csp_report endpoint."""

from __future__ import annotations

import json

from django.test import TestCase


class CspReportEndpointTest(TestCase):
    def test_valid_payload_returns_204(self) -> None:
        payload = {
            "csp-report": {
                "document-uri": "https://example.test/",
                "violated-directive": "script-src",
                "blocked-uri": "inline",
                "source-file": "https://example.test/page",
                "line-number": 42,
            }
        }
        response = self.client.post(
            "/csp-report/",
            data=json.dumps(payload),
            content_type="application/csp-report",
        )
        self.assertEqual(response.status_code, 204)

    def test_invalid_json_still_returns_204(self) -> None:
        response = self.client.post(
            "/csp-report/",
            data="not-valid-json{",
            content_type="application/csp-report",
        )
        self.assertEqual(response.status_code, 204)

    def test_non_object_json_returns_204(self) -> None:
        """POS-5: een JSON-array/-string/-getal gaf een 500 op payload.get()."""
        for body in ('[{"type": "csp-violation"}]', '"x"', "5", '{"csp-report": "x"}'):
            response = self.client.post(
                "/csp-report/", data=body, content_type="application/csp-report"
            )
            self.assertEqual(response.status_code, 204, body)

    def test_get_request_is_rejected(self) -> None:
        response = self.client.get("/csp-report/")
        self.assertEqual(response.status_code, 405)
