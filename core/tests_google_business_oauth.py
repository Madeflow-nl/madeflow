"""Tests voor de Google Business Profile OAuth-flow (start + callback + service).

Gemockte ``requests`` op het service-module-niveau dekt zowel de view-flow als de
token-service. Dekt: happy path (tokens versleuteld opgeslagen, refresh-token
aanwezig, accounts/locations gecached), mislukte exchange, state-replay (400),
permission-gate op de start-view, refresh bij verlopen token, fail-closed config,
en dat het access-token niet in logs lekt.
"""

from __future__ import annotations

import requests
from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.test import Client, override_settings

from core.model_fields import _ENC_PREFIX
from core.models import GoogleBusinessConfig, TenantStaff
from core.services.google_business_oauth import (
    GoogleBusinessOAuthError,
    get_valid_token,
    store_tokens,
)
from core.services.oauth_state import consume_oauth_state, store_oauth_state
from core.test_base import MadeFlowTestCase
from core.test_oauth import oauth_callback_and_finish
from orders.services.accounting_credentials import get_secret

User = get_user_model()

GOOGLE_SETTINGS = {
    "GOOGLE_BUSINESS_CLIENT_ID": "test-client-id",
    "GOOGLE_BUSINESS_CLIENT_SECRET": "test-secret",
    "GOOGLE_BUSINESS_REDIRECT_URI": "https://madeflow.nl/oauth/callback/google/",
}


def _token_response(**body: object) -> object:
    from unittest.mock import MagicMock

    resp = MagicMock(status_code=200)
    resp.raise_for_status = lambda: None
    resp.json = lambda: body
    return resp


@override_settings(ALLOWED_HOSTS=["*"], **GOOGLE_SETTINGS)
class GoogleOAuthStartTests(MadeFlowTestCase):
    """Start-view: redirect-URL, login-gate, OWNER-gate, fail-closed config."""

    START_URL = "/oauth/start/google/"

    def test_start_redirects_to_google_with_offline_consent(self) -> None:
        resp = self.client.get(self.START_URL)
        self.assertEqual(resp.status_code, 302)
        url = str(resp.url)  # type: ignore[attr-defined]
        self.assertIn("accounts.google.com/o/oauth2/v2/auth", url)
        self.assertIn("test-client-id", url)
        # Zonder access_type=offline + prompt=consent geen refresh-token.
        self.assertIn("access_type=offline", url)
        self.assertIn("prompt=consent", url)
        self.assertIn("business.manage", url)

    def test_start_requires_login(self) -> None:
        resp = Client().get(self.START_URL)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", str(resp.url))  # type: ignore[attr-defined]

    def test_start_denied_for_non_owner(self) -> None:
        baker = User.objects.create_user(username="baker", password="bakerpass")
        TenantStaff.objects.create(user=baker, tenant=self.tenant, role=TenantStaff.ROLE_BAKER)
        client = Client()
        client.login(username="baker", password="bakerpass")
        resp = client.get(self.START_URL)
        self.assertEqual(resp.status_code, 403)

    @override_settings(GOOGLE_BUSINESS_CLIENT_ID="")
    def test_start_without_client_id_fails_closed(self) -> None:
        resp = self.client.get(self.START_URL)
        self.assertEqual(resp.status_code, 302)
        # Terug naar instellingen, niet stilzwijgend door naar een kapotte Google-URL.
        self.assertNotIn("accounts.google.com", str(resp.url))  # type: ignore[attr-defined]
        self.assertIn("settings/google", str(resp.url))  # type: ignore[attr-defined]


@override_settings(ALLOWED_HOSTS=["*"], MADEFLOW_DOMAIN="madeflow.nl", **GOOGLE_SETTINGS)
class GoogleOAuthCallbackTests(MadeFlowTestCase):
    """Callback-view op de landing-host: tokens, fetch, fail-open, state-gate."""

    CALLBACK_URL = "/oauth/callback/google/"

    def _get_callback(self, **params: str) -> HttpResponse:
        """Callback op madeflow.nl, daarna de afrondstap op de tenant-host (B1)."""
        return oauth_callback_and_finish(
            Client(), self.CALLBACK_URL, params, finish_client=self.client, HTTP_HOST="madeflow.nl"
        )

    @staticmethod
    def _fake_api_get(url: str, **kwargs: object) -> object:
        from unittest.mock import MagicMock

        resp = MagicMock(status_code=200)
        resp.raise_for_status = lambda: None
        if "/locations" in url:
            resp.json = lambda: {"locations": [{"name": "locations/1", "title": "Mijn Winkel"}]}
        else:  # accounts.list
            resp.json = lambda: {"accounts": [{"name": "accounts/9", "accountName": "Bakkerij X"}]}
        return resp

    @override_settings()
    def test_happy_path_stores_encrypted_tokens_and_caches_locations(self) -> None:
        from unittest.mock import patch

        state = store_oauth_state(self.tenant.pk, "google", user_id=self.user.pk)
        with (
            patch(
                "core.services.google_business_oauth.requests.post",
                return_value=_token_response(
                    access_token="at-google", refresh_token="rt-google", expires_in=3600
                ),
            ),
            patch(
                "core.services.google_business_oauth.requests.get",
                side_effect=self._fake_api_get,
            ),
        ):
            resp = self._get_callback(code="auth-code", state=state)

        self.assertEqual(resp.status_code, 302)
        self.assertIn("status=gelukt", str(resp.url))  # type: ignore[attr-defined]

        config = GoogleBusinessConfig.objects.get(tenant=self.tenant)
        self.assertTrue(config.is_active)
        self.assertEqual(config.last_error, "")

        # Ruwe DB-waarde: tokens enc::-versleuteld, refresh-token aanwezig.
        raw = GoogleBusinessConfig.objects.values_list("credentials", flat=True).get(pk=config.pk)
        self.assertTrue(raw["access_token"].startswith(_ENC_PREFIX))
        self.assertTrue(raw["refresh_token"].startswith(_ENC_PREFIX))
        self.assertNotIn("at-google", raw["access_token"])
        # Account + locaties gecached voor de mapping (COMMIT_4).
        self.assertEqual(raw["account_name"], "Bakkerij X")
        self.assertEqual(raw["google_account"], "accounts/9")
        self.assertEqual(raw["locations"], [{"name": "locations/1", "title": "Mijn Winkel"}])

    def test_failed_exchange_redirects_mislukt_without_config(self) -> None:
        from unittest.mock import MagicMock, patch

        state = store_oauth_state(self.tenant.pk, "google", user_id=self.user.pk)
        err_resp = MagicMock(status_code=400)

        def _raise() -> None:
            raise requests.HTTPError(response=err_resp)

        err_resp.raise_for_status = _raise
        with patch("core.services.google_business_oauth.requests.post", return_value=err_resp):
            resp = self._get_callback(code="bad-code", state=state)

        self.assertEqual(resp.status_code, 302)
        self.assertIn("status=mislukt", str(resp.url))  # type: ignore[attr-defined]
        self.assertFalse(GoogleBusinessConfig.objects.filter(tenant=self.tenant).exists())

    def test_used_state_replay_returns_400(self) -> None:
        state = store_oauth_state(self.tenant.pk, "google", user_id=self.user.pk)
        consume_oauth_state(state)  # nonce opgebruikt
        resp = self._get_callback(code="x", state=state)
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(GoogleBusinessConfig.objects.filter(tenant=self.tenant).exists())

    def test_unknown_state_returns_400(self) -> None:
        resp = self._get_callback(code="x", state="does-not-exist")
        self.assertEqual(resp.status_code, 400)

    def test_fetch_failure_is_fail_open_and_token_not_logged(self) -> None:
        from unittest.mock import patch

        state = store_oauth_state(self.tenant.pk, "google", user_id=self.user.pk)
        with (
            patch(
                "core.services.google_business_oauth.requests.post",
                return_value=_token_response(
                    access_token="at-google", refresh_token="rt-google", expires_in=3600
                ),
            ),
            patch(
                "core.services.google_business_oauth.requests.get",
                side_effect=RuntimeError("accounts-fetch kapot"),
            ),
            self.assertLogs("core.views_google_business_oauth", level="INFO") as cm,
        ):
            resp = self._get_callback(code="auth-code", state=state)

        # Fail-open: koppeling staat ondanks mislukte fetch.
        self.assertEqual(resp.status_code, 302)
        self.assertIn("status=gelukt", str(resp.url))  # type: ignore[attr-defined]
        self.assertTrue(GoogleBusinessConfig.objects.get(tenant=self.tenant).is_active)
        # Het access-token mag niet in de logregels belanden.
        for record in cm.records:
            self.assertNotIn("at-google", record.getMessage())
            for arg in record.args or ():
                self.assertNotIn("at-google", str(arg))


@override_settings(**GOOGLE_SETTINGS)
class GoogleTokenServiceTests(MadeFlowTestCase):
    """Token-service: refresh bij verloop, behoud refresh-token, fail-closed config."""

    def test_get_valid_token_refreshes_when_expired(self) -> None:
        from unittest.mock import patch

        config = GoogleBusinessConfig.objects.create(tenant=self.tenant)
        store_tokens(config, "old-at", "rt-google", expires_in=-100)  # al verlopen

        with patch(
            "core.services.google_business_oauth.requests.post",
            # Google geeft bij refresh geen nieuw refresh-token terug.
            return_value=_token_response(access_token="new-at", expires_in=3600),
        ):
            token = get_valid_token(config)

        self.assertEqual(token, "new-at")
        config.refresh_from_db()
        self.assertEqual(get_secret(config.credentials, "access_token"), "new-at")
        # Oude refresh-token blijft behouden.
        self.assertEqual(get_secret(config.credentials, "refresh_token"), "rt-google")

    @override_settings(GOOGLE_BUSINESS_CLIENT_ID="", GOOGLE_BUSINESS_CLIENT_SECRET="")
    def test_refresh_without_config_fails_closed(self) -> None:
        config = GoogleBusinessConfig.objects.create(tenant=self.tenant)
        store_tokens(config, "at", "rt-google", expires_in=-100)
        with self.assertRaises(GoogleBusinessOAuthError):
            get_valid_token(config)


@override_settings(ALLOWED_HOSTS=["*"], MADEFLOW_DOMAIN="madeflow.nl", **GOOGLE_SETTINGS)
class GoogleOAuthPhishingTests(MadeFlowTestCase):
    """B1: een vreemde goedkeuring landt nooit in deze bakkerij."""

    CALLBACK_URL = "/oauth/callback/google/"

    def test_slachtoffer_zonder_sessie_wisselt_niets_in(self) -> None:
        from unittest.mock import patch

        state = store_oauth_state(self.tenant.pk, "google", user_id=self.user.pk)
        with patch("core.services.google_business_oauth.requests.post") as mock_post:
            resp = oauth_callback_and_finish(
                Client(),
                self.CALLBACK_URL,
                {"code": "victim", "state": state},
                finish_client=Client(),
                HTTP_HOST="madeflow.nl",
            )
        mock_post.assert_not_called()
        self.assertIn("/login/", str(resp.url))  # type: ignore[attr-defined]
        self.assertFalse(GoogleBusinessConfig.objects.filter(tenant=self.tenant).exists())

    def test_andere_eigenaar_wisselt_niets_in(self) -> None:
        from unittest.mock import patch

        other = get_user_model().objects.create_user(username="google_eigenaar2", password="x")
        TenantStaff.objects.create(tenant=self.tenant, user=other, role=TenantStaff.ROLE_OWNER)
        other_client = Client()
        other_client.force_login(other)
        state = store_oauth_state(self.tenant.pk, "google", user_id=self.user.pk)
        with patch("core.services.google_business_oauth.requests.post") as mock_post:
            resp = oauth_callback_and_finish(
                Client(),
                self.CALLBACK_URL,
                {"code": "victim", "state": state},
                finish_client=other_client,
                HTTP_HOST="madeflow.nl",
            )
        mock_post.assert_not_called()
        self.assertIn("status=mislukt", str(resp.url))  # type: ignore[attr-defined]
        self.assertFalse(GoogleBusinessConfig.objects.filter(tenant=self.tenant).exists())

    def test_demo_tenant_start_geweigerd(self) -> None:
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        resp = self.client.get("/oauth/start/google/")
        self.assertEqual(resp.status_code, 403)
