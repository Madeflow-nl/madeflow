"""Tests voor de read-only BakteamROOD-runtimeprobe."""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from audit_checks.runtime_probe import (
    ProbeConfigurationError,
    RuntimeResponse,
    build_report,
    fetch_runtime,
)

NOW = datetime(2026, 9, 3, 12, tzinfo=UTC)
SECURE_HEADERS = {
    "Content-Security-Policy": "default-src 'self'",
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Strict-Transport-Security": "max-age=31536000",
}


def _response(_url: str) -> RuntimeResponse:
    return RuntimeResponse(200, "https://feature.example/", SECURE_HEADERS)


class RuntimeProbeTests(SimpleTestCase):
    @patch("audit_checks.runtime_probe.outbound_request")
    def test_fetch_gebruikt_gepind_transport_en_sluit_response(
        self, mock_request: MagicMock
    ) -> None:
        response = mock_request.return_value
        response.status_code = 204
        response.url = "https://feature.example/healthz/"
        response.headers = SECURE_HEADERS

        result = fetch_runtime("https://feature.example/healthz/")

        self.assertEqual(result.status_code, 204)
        mock_request.assert_called_once_with(
            "GET",
            "https://feature.example/healthz/",
            timeout=10,
            headers={"User-Agent": "bakteamrood-runtime-probe 1.0"},
            stream=True,
        )
        response.close.assert_called_once_with()

    def test_feature_server_met_veilige_headers_is_schoon(self) -> None:
        report, returncode = build_report(
            {
                "BAKTEAMROOD_RUNTIME_ENV": "feature_server",
                "BAKTEAMROOD_RUNTIME_URL": "https://feature.example/",
            },
            fetcher=_response,
            now=NOW,
        )

        self.assertEqual(returncode, 0)
        self.assertEqual(report["findings"], [])

    def test_ontbrekende_header_is_finding(self) -> None:
        response = RuntimeResponse(200, "https://feature.example/", {})

        report, returncode = build_report(
            {
                "BAKTEAMROOD_RUNTIME_ENV": "feature_server",
                "BAKTEAMROOD_RUNTIME_URL": "https://feature.example/",
            },
            fetcher=lambda _url: response,
            now=NOW,
        )

        self.assertEqual(returncode, 1)
        self.assertTrue(report["findings"])

    def test_productie_controleert_verse_versleutelde_dump(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            dump = Path(temporary) / "dump_20260903T120000Z.sql.gz.age"
            dump.write_bytes(b"encrypted")
            timestamp = NOW.timestamp() - 3600
            os.utime(dump, (timestamp, timestamp))

            report, returncode = build_report(
                {
                    "BAKTEAMROOD_RUNTIME_ENV": "production",
                    "BAKTEAMROOD_RUNTIME_URL": "https://app.example/",
                    "BAKTEAMROOD_BACKUP_DIR": temporary,
                    "BACKUP_MONITOR_ENABLED": "1",
                },
                fetcher=_response,
                now=NOW,
            )

        self.assertEqual(returncode, 0)
        self.assertEqual(report["findings"], [])

    def test_productie_zonder_backuppad_is_incomplete(self) -> None:
        with self.assertRaisesMessage(ProbeConfigurationError, "BAKTEAMROOD_BACKUP_DIR"):
            build_report(
                {
                    "BAKTEAMROOD_RUNTIME_ENV": "production",
                    "BAKTEAMROOD_RUNTIME_URL": "https://app.example/",
                    "BACKUP_MONITOR_ENABLED": "1",
                },
                fetcher=_response,
                now=NOW,
            )

    @patch("audit_checks.runtime_probe.outbound_request")
    def test_url_met_credentials_wordt_voor_netwerk_geweigerd(self, mock_open: MagicMock) -> None:
        with self.assertRaises(ProbeConfigurationError):
            build_report(
                {
                    "BAKTEAMROOD_RUNTIME_ENV": "feature_server",
                    "BAKTEAMROOD_RUNTIME_URL": "https://user:secret@example.com/",
                },
                now=NOW,
            )

        mock_open.assert_not_called()
