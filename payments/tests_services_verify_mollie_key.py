"""Tests voor ``verify_mollie_api_key``: live key-test, fail-closed.

Geen DB/tenant nodig (pure functie) - daarom SimpleTestCase. De Mollie-client
wordt gemockt zodat er geen echte netwerk-call naar Mollie gaat.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from payments.services import verify_mollie_api_key

_CLIENT = "payments.services.MollieClient"
_KEY = "test_aBcD1234567890aBcD1234567890xy"


class VerifyMollieApiKeyTests(SimpleTestCase):
    """Alleen een key die Mollie accepteert geeft True; al het andere False."""

    def test_empty_key_is_false_without_touching_mollie(self) -> None:
        with patch(_CLIENT) as mock_client:
            self.assertFalse(verify_mollie_api_key(""))
        mock_client.assert_not_called()

    def test_working_key_returns_true(self) -> None:
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            mock_client.return_value = client
            self.assertTrue(verify_mollie_api_key(_KEY))
            client.set_api_key.assert_called_once_with(_KEY)
            client.methods.list.assert_called_once()

    def test_key_rejected_by_mollie_returns_false(self) -> None:
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.side_effect = Exception("401 Unauthorized")
            mock_client.return_value = client
            self.assertFalse(verify_mollie_api_key("live_doesnotwork000000000000000"))

    def test_network_error_returns_false(self) -> None:
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.side_effect = OSError("connection refused")
            mock_client.return_value = client
            self.assertFalse(verify_mollie_api_key(_KEY))
