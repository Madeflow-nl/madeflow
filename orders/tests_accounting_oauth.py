"""Tests for OAuth2 token refresh (Moneybird + Exact Online)."""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.accounting_credentials import get_secret
from orders.services.accounting_oauth import get_valid_token, refresh_token


class RefreshTokenDispatchTests(MadeFlowTestCase):
    """Test refresh_token() dispatch en error cases."""

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "old-token",
                "refresh_token": "rt-123",
                "expires_at": 0,
            },
        )

    def test_raises_if_no_refresh_token(self) -> None:
        self.config.credentials = {"access_token": "old"}
        self.config.save(update_fields=["credentials"])
        with self.assertRaises(AccountingSyncError, msg="Geen refresh token"):
            refresh_token(self.config)

    def test_raises_for_unsupported_provider(self) -> None:
        self.config.provider = "snelstart"
        self.config.save(update_fields=["provider"])
        with self.assertRaises(AccountingSyncError, msg="niet ondersteund"):
            refresh_token(self.config)

    @patch("orders.services.accounting_oauth.requests.post")
    def test_dispatches_to_moneybird(self, mock_post: MagicMock) -> None:
        mock_post.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "access_token": "new-at",
                "refresh_token": "new-rt",
                "expires_in": 3600,
            },
        )
        mock_post.return_value.raise_for_status = MagicMock()

        result = refresh_token(self.config)

        self.assertEqual(result, "new-at")
        mock_post.assert_called_once()
        call_kwargs = mock_post.call_args
        self.assertIn("moneybird.com", call_kwargs[0][0])


class RefreshMoneybirdTests(MadeFlowTestCase):
    """Test _refresh_moneybird() detail behavior."""

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "old-token",
                "refresh_token": "rt-moneybird",
                "expires_at": 0,
            },
        )

    @patch("orders.services.accounting_oauth.requests.post")
    def test_stores_new_tokens(self, mock_post: MagicMock) -> None:
        mock_post.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "access_token": "fresh-at",
                "refresh_token": "fresh-rt",
                "expires_in": 3600,
            },
        )
        mock_post.return_value.raise_for_status = MagicMock()

        refresh_token(self.config)
        self.config.refresh_from_db()

        self.assertEqual(get_secret(self.config.credentials, "access_token"), "fresh-at")
        self.assertEqual(get_secret(self.config.credentials, "refresh_token"), "fresh-rt")
        self.assertGreater(self.config.credentials["expires_at"], time.time())

    @patch("orders.services.accounting_oauth.requests.post")
    def test_401_sets_last_error(self, mock_post: MagicMock) -> None:
        response = MagicMock(status_code=401)
        response.raise_for_status.side_effect = __import__("requests").exceptions.HTTPError(
            response=response
        )
        mock_post.return_value = response

        with self.assertRaises(AccountingSyncError):
            refresh_token(self.config)

        self.config.refresh_from_db()
        self.assertIn("koppel opnieuw", self.config.last_error)

    @patch("orders.services.accounting_oauth.requests.post")
    def test_400_sets_last_error(self, mock_post: MagicMock) -> None:
        response = MagicMock(status_code=400)
        response.raise_for_status.side_effect = __import__("requests").exceptions.HTTPError(
            response=response
        )
        mock_post.return_value = response

        with self.assertRaises(AccountingSyncError):
            refresh_token(self.config)

        self.config.refresh_from_db()
        self.assertIn("koppel opnieuw", self.config.last_error)


class GetValidTokenTests(MadeFlowTestCase):
    """Test get_valid_token() refresh trigger."""

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "cached-token",
                "refresh_token": "rt-123",
                "expires_at": int(time.time()) + 3600,
            },
        )

    def test_returns_cached_if_not_expired(self) -> None:
        result = get_valid_token(self.config)
        self.assertEqual(result, "cached-token")

    @patch("orders.services.accounting_oauth.requests.post")
    def test_refreshes_if_expired(self, mock_post: MagicMock) -> None:
        self.config.credentials["expires_at"] = 0
        self.config.save(update_fields=["credentials"])

        mock_post.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "access_token": "refreshed",
                "refresh_token": "new-rt",
                "expires_in": 3600,
            },
        )
        mock_post.return_value.raise_for_status = MagicMock()

        result = get_valid_token(self.config)
        self.assertEqual(result, "refreshed")
