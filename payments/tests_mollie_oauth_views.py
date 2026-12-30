"""Tests voor de Mollie-OAuth-views + callback-form.

Start-view (owner-only, tenant-domein) en callback-view (host-vast op de landing,
nonce als gate). Mollie/service gemockt. Dekt de misbruikscenario's: niet-owner
geweigerd, provider-mismatch -> 400, replay -> 400, geweigerde toestemming ->
nette terugkeer. Zie docs/features/mollie-connect.md.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.http import HttpResponse
from django.test import Client, override_settings
from django.urls import reverse

from core.models import Tenant, TenantStaff
from core.services.oauth_state import store_oauth_state
from core.test_base import MadeFlowTestCase, vereist_app
from core.test_oauth import oauth_callback_and_finish
from payments.models import TenantPaymentSettings

_START = "payments.views_mollie_oauth"


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class MollieOAuthStartViewTests(MadeFlowTestCase):
    """De start-view: owner-only, redirect naar de authorize-URL."""

    def test_owner_redirected_to_authorize_url(self) -> None:
        with patch(
            f"{_START}.build_authorize_url",
            return_value="https://my.mollie.com/oauth2/authorize?state=NONCE",
        ) as mock_build:
            response = self.client.get(reverse("payments:mollie_oauth_start"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "https://my.mollie.com/oauth2/authorize?state=NONCE")
        mock_build.assert_called_once()

    def test_non_owner_denied(self) -> None:
        klant = User.objects.create_user(username="klant_no_owner", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        self.client.logout()
        self.client.login(username="klant_no_owner", password="pw")
        response = self.client.get(reverse("payments:mollie_oauth_start"))
        self.assertIn(response.status_code, (302, 403, 404))

    def test_missing_config_returns_to_tab_with_error(self) -> None:
        from payments.mollie_oauth import MollieOAuthError

        with patch(f"{_START}.build_authorize_url", side_effect=MollieOAuthError("geen config")):
            response = self.client.get(reverse("payments:mollie_oauth_start"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("koppeling=mollie", response["Location"])
        self.assertIn("status=fout", response["Location"])


@override_settings(ALLOWED_HOSTS=["*"])
class MollieOAuthCallbackViewTests(MadeFlowTestCase):
    """De callback-view: nonce-gated, parkeert en stuurt door naar de afrondstap.

    De callback draait op de landing-host (zonder sessie); de afrondstap op de
    tenant-host met de ingelogde starter (B1). ``_cb`` volgt die doorverwijzing.
    """

    def _cb(self, params: dict[str, str], finish_client: Client | None = None) -> HttpResponse:
        return oauth_callback_and_finish(
            Client(),
            "/oauth/callback/mollie/",
            params,
            finish_client=finish_client or self.client,
            HTTP_HOST=settings.MADEFLOW_DOMAIN,
        )

    def test_happy_calls_service_and_redirects_gelukt(self) -> None:
        nonce = store_oauth_state(self.tenant.pk, "mollie", user_id=self.user.pk)

        def _mark_connected(tenant: Tenant, code: str) -> None:
            ps = TenantPaymentSettings.objects.get(tenant=tenant)
            ps.mollie_oauth_status = TenantPaymentSettings.MOLLIE_OAUTH_STATUS_CONNECTED
            ps.save(update_fields=["mollie_oauth_status"])

        with patch(f"{_START}.handle_callback", side_effect=_mark_connected) as mock_handle:
            response = self._cb({"code": "auth_code", "state": nonce})

        mock_handle.assert_called_once()
        self.assertEqual(response.status_code, 302)
        self.assertIn("koppeling=mollie", response["Location"])
        self.assertIn("status=gelukt", response["Location"])

    def test_verify_failed_redirects_fout(self) -> None:
        nonce = store_oauth_state(self.tenant.pk, "mollie", user_id=self.user.pk)
        # Service laat de status op "fout" (verifieer-op-koppelen mislukte).
        with patch(f"{_START}.handle_callback") as mock_handle:
            response = self._cb({"code": "auth_code", "state": nonce})
        mock_handle.assert_called_once()
        self.assertEqual(response.status_code, 302)
        self.assertIn("status=fout", response["Location"])

    def test_denied_consent_returns_without_calling_service(self) -> None:
        nonce = store_oauth_state(self.tenant.pk, "mollie", user_id=self.user.pk)
        with patch(f"{_START}.handle_callback") as mock_handle:
            response = self._cb({"error": "access_denied", "state": nonce})
        mock_handle.assert_not_called()
        self.assertEqual(response.status_code, 302)
        self.assertIn("status=fout", response["Location"])

    def test_replayed_nonce_is_400(self) -> None:
        nonce = store_oauth_state(self.tenant.pk, "mollie", user_id=self.user.pk)
        with patch(f"{_START}.handle_callback", return_value=None):
            first = self._cb({"code": "c", "state": nonce})
            self.assertEqual(first.status_code, 302)
            # Tweede keer met hetzelfde (al-geconsumeerde) nonce -> fail-closed.
            second = self._cb({"code": "c", "state": nonce})
        self.assertEqual(second.status_code, 400)

    def test_wrong_provider_nonce_is_400(self) -> None:
        nonce = store_oauth_state(self.tenant.pk, "moneybird", user_id=self.user.pk)
        with patch(f"{_START}.handle_callback") as mock_handle:
            response = self._cb({"code": "c", "state": nonce})
        mock_handle.assert_not_called()
        self.assertEqual(response.status_code, 400)

    def test_missing_state_is_400(self) -> None:
        response = self._cb({"code": "c"})
        self.assertEqual(response.status_code, 400)

    @vereist_app("onboarding")
    def test_onboarding_return_redirects_to_wizard_not_settings(self) -> None:
        # return_to="onboarding" -> terug in de wizard, niet naar de Betaling-tab.
        nonce = store_oauth_state(self.tenant.pk, "mollie", "onboarding", user_id=self.user.pk)
        with patch(f"{_START}.handle_callback") as mock_handle:
            response = self._cb({"code": "c", "state": nonce})
        mock_handle.assert_called_once()
        self.assertEqual(response.status_code, 302)
        self.assertIn("/onboarding/", response["Location"])
        self.assertNotIn("koppeling=mollie", response["Location"])


@override_settings(ALLOWED_HOSTS=["*"])
class MollieOAuthPhishingTests(MadeFlowTestCase):
    """B1: een vreemde goedkeuring landt nooit in deze bakkerij."""

    def _callback(self, nonce: str) -> Any:
        return Client().get(
            "/oauth/callback/mollie/",
            {"code": "victim_code", "state": nonce},
            HTTP_HOST=settings.MADEFLOW_DOMAIN,
        )

    def test_slachtoffer_zonder_sessie_wisselt_niets_in(self) -> None:
        nonce = store_oauth_state(self.tenant.pk, "mollie", user_id=self.user.pk)
        with patch(f"{_START}.handle_callback") as mock_handle:
            response = oauth_callback_and_finish(
                Client(),
                "/oauth/callback/mollie/",
                {"code": "victim_code", "state": nonce},
                HTTP_HOST=settings.MADEFLOW_DOMAIN,
            )
        mock_handle.assert_not_called()
        self.assertIn("/login/", response["Location"])

    def test_andere_eigenaar_wisselt_niets_in(self) -> None:
        other = User.objects.create_user(username="mollie_eigenaar2", password="pw")
        TenantStaff.objects.create(tenant=self.tenant, user=other, role=TenantStaff.ROLE_OWNER)
        other_client = Client()
        other_client.force_login(other)
        nonce = store_oauth_state(self.tenant.pk, "mollie", user_id=self.user.pk)
        with patch(f"{_START}.handle_callback") as mock_handle:
            response = oauth_callback_and_finish(
                Client(),
                "/oauth/callback/mollie/",
                {"code": "victim_code", "state": nonce},
                finish_client=other_client,
                HTTP_HOST=settings.MADEFLOW_DOMAIN,
            )
        mock_handle.assert_not_called()
        self.assertIn("status=fout", response["Location"])

    def test_state_zonder_starter_400(self) -> None:
        nonce = store_oauth_state(self.tenant.pk, "mollie")
        self.assertEqual(self._callback(nonce).status_code, 400)

    def test_demo_tenant_start_geweigerd(self) -> None:
        from django.core.exceptions import PermissionDenied

        from payments.mollie_oauth import build_authorize_url

        self.tenant.is_demo = True
        with self.assertRaises(PermissionDenied):
            build_authorize_url(self.tenant, user_id=self.user.pk)
