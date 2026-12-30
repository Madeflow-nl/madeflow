"""Inloggen via de auto-login-link uit een mail laat een activiteit achter (klant-tijdlijn)."""

from __future__ import annotations

import time
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import override_settings

from accounts.models import CustomerAccount
from accounts.views.tokens import SHOP_AUTO_LOGIN_MAX_AGE, make_shop_auto_login_token
from core.models import ActivityLog
from core.test_base import TwoTenantTestCase

ACTION = "webshop_ingelogd_via_link"
SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1"


@override_settings(ROOT_URLCONF="shop.urls")
class AutoLoginActivityTests(TwoTenantTestCase):
    """shop_auto_login logt ná een geslaagde login, fail-open, en nooit bij weigering."""

    def setUp(self) -> None:
        super().setUp()
        self.client.logout()
        self.account_user = User.objects.create_user(username="sil@test.nl", password="x")
        CustomerAccount.objects.create(
            user=self.account_user, customer=self.customer, tenant=self.tenant, is_active=True
        )

    def _get(self, token: str, host: str | None = None, user_agent: str = SAFARI) -> object:
        return self.client.get(
            f"/account/auto-login/{token}/",
            HTTP_HOST=host or self.TENANT_DOMAIN,
            HTTP_USER_AGENT=user_agent,
        )

    def test_geldige_link_legt_een_activiteit_vast_voor_de_klant(self) -> None:
        self._get(make_shop_auto_login_token(self.account_user.pk))

        logs = ActivityLog.objects.filter(action=ACTION)
        self.assertEqual(logs.count(), 1)
        log = logs.get()
        self.assertEqual(log.tenant_id, self.tenant.pk)
        self.assertEqual(log.target_type, "customer")
        self.assertEqual(log.target_id, self.customer.pk)
        self.assertEqual(log.actor_id, self.account_user.pk)
        self.assertIsNone(log.ip_address)  # privacy: geen IP in de tijdlijn-bron

    def test_mail_scanner_of_script_wordt_niet_vastgelegd(self) -> None:
        for user_agent in ("", "Proofpoint URL Defense", "python-requests/2.31"):
            with self.subTest(user_agent=user_agent):
                self._get(make_shop_auto_login_token(self.account_user.pk), user_agent=user_agent)
                self.assertFalse(ActivityLog.objects.filter(action=ACTION).exists())

    def test_head_verzoek_van_een_scanner_wordt_niet_vastgelegd(self) -> None:
        token = make_shop_auto_login_token(self.account_user.pk)
        self.client.head(
            f"/account/auto-login/{token}/", HTTP_HOST=self.TENANT_DOMAIN, HTTP_USER_AGENT=SAFARI
        )
        self.assertFalse(ActivityLog.objects.filter(action=ACTION).exists())

    def test_ongeldige_link_legt_niets_vast(self) -> None:
        self._get("niet-een-token")
        self.assertFalse(ActivityLog.objects.filter(action=ACTION).exists())

    def test_verlopen_link_legt_niets_vast(self) -> None:
        token = make_shop_auto_login_token(self.account_user.pk)
        later = time.time() + SHOP_AUTO_LOGIN_MAX_AGE + 60
        with patch("django.core.signing.time.time", return_value=later):
            self._get(token)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertFalse(ActivityLog.objects.filter(action=ACTION).exists())

    def test_link_van_tenant_a_op_host_van_tenant_b_logt_niets(self) -> None:
        resp = self._get(make_shop_auto_login_token(self.account_user.pk), host=self.OTHER_DOMAIN)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(resp.status_code, 302)  # type: ignore[attr-defined]
        self.assertFalse(ActivityLog.objects.filter(action=ACTION).exists())

    def test_login_slaagt_ook_als_loggen_faalt(self) -> None:
        with patch("accounts.views.tokens.log_activity", side_effect=RuntimeError("db weg")):
            resp = self._get(make_shop_auto_login_token(self.account_user.pk))
        self.assertEqual(resp.status_code, 302)  # type: ignore[attr-defined]
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.account_user.pk)
