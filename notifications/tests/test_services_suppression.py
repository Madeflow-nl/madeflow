"""Tests voor de provider-neutrale suppression-helper (C9).

`remove_from_suppression_list` kiest op `active_provider(tenant)` de juiste
provider-API (Mailgun bounces-DELETE of Postmark suppression-delete per stream)
en behoudt de True-bij-succes / False-bij-fout-semantiek voor beide.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import requests
from django.test import TestCase, override_settings

from core.models import Tenant
from notifications.provider_suppression import remove_from_suppression_list


def _response(status_code: int) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    return resp


@override_settings(
    EMAIL_PROVIDER="mailgun",
    MAILGUN_API_KEY="mg-key",
    MAILGUN_SENDER_DOMAIN="mg.bakery.test",
    MAILGUN_API_URL="https://api.eu.mailgun.net/v3",
)
class MailgunSuppressionTests(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.mailgun_domain = "mg.bakery.test"
        self.tenant.email_provider = ""  # volg globale default (mailgun)
        self.tenant.save(update_fields=["mailgun_domain", "email_provider"])

    @patch("notifications.provider_suppression.requests.delete")
    def test_success_calls_mailgun_bounces_delete(self, mock_delete: MagicMock) -> None:
        mock_delete.return_value = _response(200)
        self.assertTrue(remove_from_suppression_list(self.tenant, "klant@example.com"))
        url = mock_delete.call_args.args[0]
        self.assertIn("/mg.bakery.test/bounces/klant@example.com", url)

    @patch("notifications.provider_suppression.requests.delete")
    def test_404_already_removed_is_true(self, mock_delete: MagicMock) -> None:
        mock_delete.return_value = _response(404)
        self.assertTrue(remove_from_suppression_list(self.tenant, "klant@example.com"))

    @patch("notifications.provider_suppression.requests.delete")
    def test_5xx_is_false(self, mock_delete: MagicMock) -> None:
        mock_delete.return_value = _response(500)
        self.assertFalse(remove_from_suppression_list(self.tenant, "klant@example.com"))

    @patch("notifications.provider_suppression.requests.delete")
    def test_network_error_is_false(self, mock_delete: MagicMock) -> None:
        mock_delete.side_effect = requests.RequestException("boom")
        self.assertFalse(remove_from_suppression_list(self.tenant, "klant@example.com"))

    @override_settings(MAILGUN_API_KEY="")
    @patch("notifications.provider_suppression.requests.delete")
    def test_missing_key_is_false_no_call(self, mock_delete: MagicMock) -> None:
        self.assertFalse(remove_from_suppression_list(self.tenant, "klant@example.com"))
        mock_delete.assert_not_called()


@override_settings(
    EMAIL_PROVIDER="mailgun",
    POSTMARK_SERVER_TOKEN="pm-token",
    POSTMARK_API_URL="https://api.postmarkapp.com",
)
class PostmarkSuppressionTests(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        # Per-tenant override naar Postmark terwijl de globale default mailgun is.
        self.tenant.email_provider = "postmark"
        self.tenant.save(update_fields=["email_provider"])

    @patch("notifications.provider_suppression.requests.post")
    def test_override_uses_postmark_suppression_delete(self, mock_post: MagicMock) -> None:
        mock_post.return_value = _response(200)
        self.assertTrue(remove_from_suppression_list(self.tenant, "klant@example.com"))
        url = mock_post.call_args.args[0]
        self.assertIn("/message-streams/outbound/suppressions/delete", url)
        body = mock_post.call_args.kwargs["json"]
        self.assertEqual(body["Suppressions"][0]["EmailAddress"], "klant@example.com")
        headers = mock_post.call_args.kwargs["headers"]
        self.assertEqual(headers["X-Postmark-Server-Token"], "pm-token")

    @patch("notifications.provider_suppression.requests.post")
    def test_5xx_is_false(self, mock_post: MagicMock) -> None:
        mock_post.return_value = _response(500)
        self.assertFalse(remove_from_suppression_list(self.tenant, "klant@example.com"))

    @patch("notifications.provider_suppression.requests.post")
    def test_network_error_is_false(self, mock_post: MagicMock) -> None:
        mock_post.side_effect = requests.RequestException("boom")
        self.assertFalse(remove_from_suppression_list(self.tenant, "klant@example.com"))

    @override_settings(POSTMARK_SERVER_TOKEN="")
    @patch("notifications.provider_suppression.requests.post")
    def test_missing_token_is_false_no_call(self, mock_post: MagicMock) -> None:
        self.assertFalse(remove_from_suppression_list(self.tenant, "klant@example.com"))
        mock_post.assert_not_called()

    @patch("notifications.provider_suppression.requests.delete")
    @patch("notifications.provider_suppression.requests.post")
    def test_postmark_provider_does_not_call_mailgun(
        self, mock_post: MagicMock, mock_delete: MagicMock
    ) -> None:
        mock_post.return_value = _response(200)
        remove_from_suppression_list(self.tenant, "klant@example.com")
        mock_delete.assert_not_called()
