"""Tests voor de Mollie-OAuth-service (`payments/mollie_oauth.py`).

Mollie gemockt via ``@patch`` op de client. Dekt: happy-koppelen (token
versleuteld opgeslagen, status gekoppeld), verifieer-op-koppelen faalt (niets
opgeslagen, status fout), ``is_mollie_connected`` (OAuth + plak-token-fallback),
``disconnect``, tenant-isolatie en fail-closed bij ontbrekende config/creds.
Zie docs/features/mollie-connect.md.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from django.test import override_settings

from core.services.encrypted_credentials import get_secret, set_secret
from core.test_base import TwoTenantTestCase
from payments.models import TenantPaymentSettings
from payments.mollie_oauth import (
    MollieOAuthError,
    build_authorize_url,
    disconnect,
    get_valid_mollie_client,
    handle_callback,
    is_mollie_connected,
)

_CLIENT = "payments.mollie_oauth.MollieClient"

_ENV = {
    "MOLLIE_OAUTH_CLIENT_ID": "app_test123",
    "MOLLIE_OAUTH_CLIENT_SECRET": "secret_test123",
    "MOLLIE_OAUTH_REDIRECT_URI": "https://madeflow.nl/oauth/callback/mollie/",
}


def _token(access: str = "acc_live_xyz", refresh: str = "ref_live_xyz") -> dict[str, Any]:
    """Een Mollie-token-dict zoals ``fetch_token`` die teruggeeft."""
    return {
        "access_token": access,
        "refresh_token": refresh,
        "expires_at": 9999999999,
        "token_type": "Bearer",
    }


def _settings(tenant: Any) -> TenantPaymentSettings:
    return TenantPaymentSettings.objects.get(tenant=tenant)


@override_settings(**_ENV)
class MollieOAuthConnectTests(TwoTenantTestCase):
    """build_authorize_url + handle_callback (happy + verifieer-faalt)."""

    @patch("payments.mollie_oauth.store_oauth_state", return_value="NONCE_ABC")
    @patch(_CLIENT)
    def test_build_authorize_url_uses_our_nonce_as_state(
        self, mock_cls: MagicMock, _mock_state: MagicMock
    ) -> None:
        client = mock_cls.return_value
        client.setup_oauth.return_value = (
            False,
            "https://my.mollie.com/oauth2/authorize?client_id=app_test123&state=LIBSTATE&scope=x",
        )
        url = build_authorize_url(self.tenant, user_id=self.user.pk)
        self.assertIn("state=NONCE_ABC", url)
        self.assertNotIn("LIBSTATE", url)

    @patch(_CLIENT)
    def test_handle_callback_happy_stores_encrypted_and_connects(self, mock_cls: MagicMock) -> None:
        client = mock_cls.return_value
        client._oauth_client.fetch_token.return_value = _token()
        client.settlements.list.return_value = [MagicMock()]  # verificatie lukt

        handle_callback(self.tenant, "auth_code_123")

        ps = _settings(self.tenant)
        self.assertEqual(
            ps.mollie_oauth_status, TenantPaymentSettings.MOLLIE_OAUTH_STATUS_CONNECTED
        )
        self.assertEqual(ps.mollie_oauth_last_error, "")
        self.assertIsNotNone(ps.mollie_oauth_last_sync_at)
        # Versleuteld opgeslagen, plat teruggelezen.
        self.assertTrue(ps.mollie_oauth_credentials["access_token"].startswith("enc::"))
        self.assertNotIn("acc_live_xyz", ps.mollie_oauth_credentials["access_token"])
        self.assertEqual(get_secret(ps.mollie_oauth_credentials, "access_token"), "acc_live_xyz")
        self.assertEqual(get_secret(ps.mollie_oauth_credentials, "refresh_token"), "ref_live_xyz")

    @patch(_CLIENT)
    def test_handle_callback_verify_fails_stores_nothing(self, mock_cls: MagicMock) -> None:
        client = mock_cls.return_value
        client._oauth_client.fetch_token.return_value = _token()
        client.settlements.list.side_effect = Exception("403 scope/test-modus")

        handle_callback(self.tenant, "auth_code_123")

        ps = _settings(self.tenant)
        self.assertEqual(ps.mollie_oauth_status, TenantPaymentSettings.MOLLIE_OAUTH_STATUS_ERROR)
        self.assertNotEqual(ps.mollie_oauth_last_error, "")
        # Geen token-resten: verifieer-op-koppelen mislukte.
        self.assertEqual(get_secret(ps.mollie_oauth_credentials, "access_token"), "")

    @patch(_CLIENT)
    def test_handle_callback_exchange_fails_stores_nothing(self, mock_cls: MagicMock) -> None:
        client = mock_cls.return_value
        client._oauth_client.fetch_token.side_effect = Exception("invalid_grant")

        handle_callback(self.tenant, "bad_code")

        ps = _settings(self.tenant)
        self.assertEqual(ps.mollie_oauth_status, TenantPaymentSettings.MOLLIE_OAUTH_STATUS_ERROR)
        self.assertEqual(get_secret(ps.mollie_oauth_credentials, "access_token"), "")

    @patch(_CLIENT)
    def test_tenant_b_token_not_visible_for_tenant_a(self, mock_cls: MagicMock) -> None:
        client = mock_cls.return_value
        client._oauth_client.fetch_token.return_value = _token(access="acc_B", refresh="ref_B")
        client.settlements.list.return_value = [MagicMock()]

        handle_callback(self.other_tenant, "code_b")

        ps_a = _settings(self.tenant)
        ps_b = _settings(self.other_tenant)
        # Tenant A heeft niets; B heeft het eigen token.
        self.assertEqual(get_secret(ps_a.mollie_oauth_credentials, "access_token"), "")
        self.assertEqual(get_secret(ps_b.mollie_oauth_credentials, "access_token"), "acc_B")


@override_settings(**_ENV)
class MollieConnectedAndDisconnectTests(TwoTenantTestCase):
    """is_mollie_connected (OAuth + plak-token-fallback) + disconnect + valid-client."""

    def test_not_connected_without_creds_or_token(self) -> None:
        self.assertFalse(is_mollie_connected(self.tenant))

    def test_connected_via_plak_token_fallback(self) -> None:
        ps = _settings(self.tenant)
        ps.mollie_settlements_token = "access_plak_token"
        ps.save(update_fields=["mollie_settlements_token"])
        self.assertTrue(is_mollie_connected(self.tenant))

    def test_connected_via_oauth_creds(self) -> None:
        ps = _settings(self.tenant)
        set_secret(ps.mollie_oauth_credentials, "access_token", "acc_x")
        ps.save(update_fields=["mollie_oauth_credentials"])
        self.assertTrue(is_mollie_connected(self.tenant))

    def test_disconnect_clears_oauth_but_leaves_plak_token(self) -> None:
        ps = _settings(self.tenant)
        set_secret(ps.mollie_oauth_credentials, "access_token", "acc_x")
        ps.mollie_oauth_status = TenantPaymentSettings.MOLLIE_OAUTH_STATUS_CONNECTED
        ps.mollie_settlements_token = "access_plak_token"
        ps.save(
            update_fields=[
                "mollie_oauth_credentials",
                "mollie_oauth_status",
                "mollie_settlements_token",
            ]
        )

        disconnect(self.tenant)

        ps.refresh_from_db()
        self.assertEqual(ps.mollie_oauth_credentials, {})
        self.assertEqual(ps.mollie_oauth_status, TenantPaymentSettings.MOLLIE_OAUTH_STATUS_NONE)
        # Plak-token blijft -> nog steeds "gekoppeld" via de fallback.
        self.assertTrue(is_mollie_connected(self.tenant))

    @patch(_CLIENT)
    def test_get_valid_mollie_client_sets_up_oauth_with_stored_token(
        self, mock_cls: MagicMock
    ) -> None:
        ps = _settings(self.tenant)
        set_secret(ps.mollie_oauth_credentials, "access_token", "acc_stored")
        set_secret(ps.mollie_oauth_credentials, "refresh_token", "ref_stored")
        ps.mollie_oauth_credentials["expires_at"] = 9999999999
        ps.save(update_fields=["mollie_oauth_credentials"])

        result = get_valid_mollie_client(self.tenant)

        self.assertIs(result, mock_cls.return_value)
        mock_cls.return_value.setup_oauth.assert_called_once()
        # Het opgeslagen (ontsleutelde) access-token gaat als token mee (arg 5).
        passed_token = mock_cls.return_value.setup_oauth.call_args[0][4]
        self.assertEqual(passed_token["access_token"], "acc_stored")

    def test_get_valid_mollie_client_without_creds_raises(self) -> None:
        with self.assertRaises(MollieOAuthError):
            get_valid_mollie_client(self.tenant)


class MollieOAuthFailClosedConfigTests(TwoTenantTestCase):
    """Lege/ontbrekende env-config -> expliciete fout, geen halve flow."""

    @override_settings(
        MOLLIE_OAUTH_CLIENT_ID="", MOLLIE_OAUTH_CLIENT_SECRET="", MOLLIE_OAUTH_REDIRECT_URI=""
    )
    def test_build_authorize_url_without_config_raises(self) -> None:
        with self.assertRaises(MollieOAuthError):
            build_authorize_url(self.tenant, user_id=self.user.pk)

    @override_settings(
        MOLLIE_OAUTH_CLIENT_ID="", MOLLIE_OAUTH_CLIENT_SECRET="", MOLLIE_OAUTH_REDIRECT_URI=""
    )
    def test_handle_callback_without_config_raises(self) -> None:
        with self.assertRaises(MollieOAuthError):
            handle_callback(self.tenant, "code")
