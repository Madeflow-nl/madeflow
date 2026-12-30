"""Tests voor de boekhoud-OAuth authorize-URL-builder (service-laag)."""

from __future__ import annotations

import urllib.parse as urlparse

from django.test import override_settings
from django.urls import reverse

from core.services.oauth_state import consume_oauth_state_full
from core.test_base import MadeFlowTestCase
from orders.services.accounting_oauth import (
    AccountingOAuthNotConfiguredError,
    build_accounting_authorize_url,
)

CONFIGURED = {
    "MONEYBIRD_CLIENT_ID": "mb-client",
    "MONEYBIRD_REDIRECT_URI": "https://madeflow.nl/oauth/callback/moneybird/",
    "EXACT_CLIENT_ID": "exact-client",
    "EXACT_REDIRECT_URI": "https://madeflow.nl/oauth/callback/exact/",
}


@override_settings(**CONFIGURED)
class BuildAccountingAuthorizeUrlTests(MadeFlowTestCase):
    """build_accounting_authorize_url bouwt per provider + draagt return_to in het nonce."""

    def _state_from(self, url: str) -> str:
        return urlparse.parse_qs(urlparse.urlparse(url).query)["state"][0]

    def test_moneybird_url_has_scope_and_state(self) -> None:
        url = build_accounting_authorize_url(self.tenant, "moneybird", user_id=self.user.pk)
        self.assertIn("moneybird.com/oauth/authorize", url)
        self.assertIn("scope=", url)
        self.assertIn("sales_invoices", url)
        self.assertIn("settings", url)
        self.assertIn("state=", url)

    def test_exact_url_has_state(self) -> None:
        url = build_accounting_authorize_url(self.tenant, "exact", user_id=self.user.pk)
        self.assertIn("exactonline.nl/api/oauth2/auth", url)
        self.assertIn("state=", url)

    def test_unknown_provider_raises(self) -> None:
        with self.assertRaises(ValueError):
            build_accounting_authorize_url(self.tenant, "snelstart", user_id=self.user.pk)

    def test_return_to_default_is_settings(self) -> None:
        url = build_accounting_authorize_url(self.tenant, "moneybird", user_id=self.user.pk)
        self.assertEqual(
            consume_oauth_state_full(self._state_from(url)),
            (self.tenant.pk, "moneybird", "settings"),
        )

    def test_return_to_onboarding_in_nonce(self) -> None:
        url = build_accounting_authorize_url(
            self.tenant, "exact", "onboarding", user_id=self.user.pk
        )
        self.assertEqual(
            consume_oauth_state_full(self._state_from(url)),
            (self.tenant.pk, "exact", "onboarding"),
        )


class NotConfiguredOAuthTests(MadeFlowTestCase):
    """Fail-closed: zonder app-sleutel of terugadres nooit naar de provider."""

    @override_settings(MONEYBIRD_CLIENT_ID="", MONEYBIRD_REDIRECT_URI="https://x/")
    def test_lege_client_id_weigert(self) -> None:
        with self.assertRaises(AccountingOAuthNotConfiguredError):
            build_accounting_authorize_url(self.tenant, "moneybird", user_id=self.user.pk)

    @override_settings(EXACT_CLIENT_ID="exact-client", EXACT_REDIRECT_URI="")
    def test_leeg_terugadres_weigert(self) -> None:
        with self.assertRaises(AccountingOAuthNotConfiguredError):
            build_accounting_authorize_url(self.tenant, "exact", user_id=self.user.pk)

    @override_settings(MONEYBIRD_CLIENT_ID="")
    def test_koppelknop_geeft_melding_in_plaats_van_redirect(self) -> None:
        response = self.client.get(reverse("orders:moneybird_oauth_start"))
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("moneybird.com", response["Location"])
        self.assertIn("status=niet_ingesteld", response["Location"])


@override_settings(**CONFIGURED)
class DemoTenantOAuthTests(MadeFlowTestCase):
    """B1: op een demo-tenant start geen koppeling (anoniem bruikbare state)."""

    def test_demo_tenant_weigert(self) -> None:
        from django.core.exceptions import PermissionDenied

        self.tenant.is_demo = True
        with self.assertRaises(PermissionDenied):
            build_accounting_authorize_url(self.tenant, "moneybird", user_id=self.user.pk)
