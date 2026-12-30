"""Tests voor de tenant-gefilterde Sentry-query (observability COMMIT_13).

``get_tenant_sentry_issues`` voedt het support-snapshot: server-side gefilterd op de
tenant-tag (geen lek tussen tenants) en fail-open (geen token / API-fout -> lege lijst,
de support-mail mag nooit blokkeren). De urllib-call wordt gemockt; geen netwerk.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings

from core.services.monitoring.sentry import get_tenant_sentry_issues

_SENTRY_CFG = {"SENTRY_API_TOKEN": "tok", "SENTRY_ORG": "org", "SENTRY_PROJECT": "proj"}
_URLOPEN = "urllib.request.urlopen"


def _fake_response(payload: object) -> MagicMock:
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode()
    cm = MagicMock()
    cm.__enter__.return_value = resp
    cm.__exit__.return_value = False
    return cm


@override_settings(**_SENTRY_CFG)
class GetTenantSentryIssuesTests(TestCase):
    """tenant-tag-filter, fail-open, parsing."""

    @patch(_URLOPEN)
    def test_query_filters_on_tenant_tag(self, mock_open: MagicMock) -> None:
        mock_open.return_value = _fake_response([])
        get_tenant_sentry_issues("bakkerij-x", hours=48, limit=5)
        req = mock_open.call_args.args[0]
        # Server-side filter op de tenant-tag + 48u-venster (geen lek tussen tenants).
        self.assertIn("bakkerij-x", req.full_url)
        self.assertIn("lastSeen", req.full_url)

    @patch(_URLOPEN)
    def test_parses_issues(self, mock_open: MagicMock) -> None:
        mock_open.return_value = _fake_response(
            [{"title": "KeyError x", "count": 7, "lastSeen": "2026-06-13T10:00:00Z"}]
        )
        issues = get_tenant_sentry_issues("x")
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["title"], "KeyError x")
        self.assertEqual(issues[0]["count"], 7)

    @patch(_URLOPEN, side_effect=OSError("boom"))
    def test_api_error_fail_open(self, _mock: MagicMock) -> None:
        self.assertEqual(get_tenant_sentry_issues("x"), [])

    @override_settings(SENTRY_API_TOKEN="")
    def test_no_token_returns_empty_without_call(self) -> None:
        with patch(_URLOPEN) as mock_open:
            result = get_tenant_sentry_issues("x")
        self.assertEqual(result, [])
        mock_open.assert_not_called()
