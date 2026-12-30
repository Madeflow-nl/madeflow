"""Tests voor de dode-man-checks (observability COMMIT_11).

Borgt de drie/vier states per bron (gemockte API, geen netwerk) en dat de
digest-opbouw een API-storing overleeft (fail-closed).
"""

from __future__ import annotations

import json
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from django.utils import timezone

from core.services.monitoring.deadman import (
    STATE_FAILED,
    STATE_NOT_CONFIGURED,
    STATE_OK,
    STATE_SILENT,
)
from core.services.monitoring.posthog import check_posthog_alive
from core.services.monitoring.sentry import check_sentry_alive
from core.test_base import FrozenTimeMixin, MadeFlowTestCase

_SENTRY = "core.services.monitoring.sentry.get_sentry_issues"
_URLOPEN = "urllib.request.urlopen"
_PH_SETTINGS = {
    "POSTHOG_PERSONAL_API_KEY": "phx_test",
    "POSTHOG_PROJECT_ID": "200922",
    "POSTHOG_API_HOST": "https://eu.posthog.com",
}


def _fake_response(payload: dict[str, object]) -> MagicMock:
    """Een nep-urlopen-contextmanager die ``payload`` als JSON teruggeeft."""
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode()
    cm = MagicMock()
    cm.__enter__.return_value = resp
    cm.__exit__.return_value = False
    return cm


class CheckSentryAliveTests(TestCase):
    """Sentry: geen stil-alarm (errors-only), wel ok / faalde / uit."""

    @patch(_SENTRY, return_value={"configured": False, "error": ""})
    def test_not_configured(self, _mock: MagicMock) -> None:
        check = check_sentry_alive()
        self.assertEqual(check.state, STATE_NOT_CONFIGURED)
        self.assertFalse(check.is_alert)

    @patch(_SENTRY, return_value={"configured": True, "error": ""})
    def test_api_reachable_ok(self, _mock: MagicMock) -> None:
        self.assertEqual(check_sentry_alive().state, STATE_OK)

    @patch(_SENTRY, return_value={"configured": True, "error": "Sentry API: HTTP 401: x"})
    def test_api_error_failed(self, _mock: MagicMock) -> None:
        check = check_sentry_alive()
        self.assertEqual(check.state, STATE_FAILED)
        self.assertTrue(check.is_alert)


@override_settings(**_PH_SETTINGS)
class CheckPosthogAliveTests(FrozenTimeMixin, TestCase):
    """PostHog: laatste-event bepaalt ok / stil; API-fout = faalde."""

    def _payload_hours_ago(self, hours: int) -> dict[str, object]:
        ts = (timezone.now() - timedelta(hours=hours)).isoformat()
        return {"results": [[ts]]}

    @patch(_URLOPEN)
    def test_recent_event_ok(self, mock_open: MagicMock) -> None:
        mock_open.return_value = _fake_response(self._payload_hours_ago(1))
        check = check_posthog_alive()
        self.assertEqual(check.state, STATE_OK)
        self.assertFalse(check.is_alert)

    @patch(_URLOPEN)
    def test_old_event_silent(self, mock_open: MagicMock) -> None:
        mock_open.return_value = _fake_response(self._payload_hours_ago(30))
        check = check_posthog_alive()
        self.assertEqual(check.state, STATE_SILENT)
        self.assertTrue(check.is_alert)

    @patch(_URLOPEN)
    def test_no_events_silent(self, mock_open: MagicMock) -> None:
        mock_open.return_value = _fake_response({"results": [[None]]})
        self.assertEqual(check_posthog_alive().state, STATE_SILENT)

    @patch(_URLOPEN)
    def test_empty_project_epoch_silent(self, mock_open: MagicMock) -> None:
        # Leeg project: max(timestamp) geeft de epoch-default (1970), geen None.
        # Niet als "event van 50+ jaar geleden" tellen, maar als "geen events".
        mock_open.return_value = _fake_response({"results": [["1970-01-01T00:00:00+00:00"]]})
        check = check_posthog_alive()
        self.assertEqual(check.state, STATE_SILENT)
        self.assertEqual(check.detail, "geen events gevonden")

    @patch(_URLOPEN, side_effect=OSError("connection refused"))
    def test_api_error_failed(self, _mock: MagicMock) -> None:
        check = check_posthog_alive()
        self.assertEqual(check.state, STATE_FAILED)
        self.assertTrue(check.is_alert)


class CheckPosthogNotConfiguredTests(TestCase):
    """Geen personal key = uit, en geen netwerk-call."""

    @override_settings(POSTHOG_PERSONAL_API_KEY="", POSTHOG_PROJECT_ID="")
    def test_no_key_not_configured(self) -> None:
        with patch(_URLOPEN) as mock_open:
            check = check_posthog_alive()
        self.assertEqual(check.state, STATE_NOT_CONFIGURED)
        self.assertFalse(check.is_alert)
        mock_open.assert_not_called()


@override_settings(**_PH_SETTINGS)
class DigestDeadmanTests(FrozenTimeMixin, MadeFlowTestCase):
    """De digest-opbouw crasht niet als beide bewakings-API's storen."""

    @patch(_SENTRY, return_value={"configured": True, "error": "Sentry API: timeout"})
    @patch(_URLOPEN, side_effect=OSError("boom"))
    def test_build_survives_api_outage(self, _open: MagicMock, _sentry: MagicMock) -> None:
        from notifications.services.mail_digest import build_mail_digest

        data = build_mail_digest()
        states = {c.source: c.state for c in data.deadman}
        self.assertEqual(states["Sentry"], STATE_FAILED)
        self.assertEqual(states["PostHog"], STATE_FAILED)
        self.assertEqual(len(data.deadman_alerts), 2)
