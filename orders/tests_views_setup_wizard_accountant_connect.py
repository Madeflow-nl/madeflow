"""De boekhouder koppelt Exact met zijn code (PLAN_BOEKHOUDWIZARD V6c, 3 dec 2026).

Elke eis uit het checkplan heeft hier een test die het misbruik probeert: een andere browser, een
ingetrokken code, een bestaande koppeling, en wat er na een geslaagde koppeling wel en niet gebeurt.
"""

from __future__ import annotations

from typing import Any
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse
from django.utils.html import escape

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.services.providers.exact_client import APPROVAL_PENDING
from orders.services.providers.registry import provider_for
from orders.services.setup_wizard import accountant_connect as connect
from orders.services.setup_wizard import invite as inv
from orders.services.setup_wizard.contract import STEP_MONEY, STEP_REVENUE_VAT

CONFIGURED = {
    "EXACT_CLIENT_ID": "exact-client",
    "EXACT_REDIRECT_URI": "https://madeflow.nl/oauth/callback/exact/",
    "ALLOWED_HOSTS": ["*"],
    "MADEFLOW_DOMAIN": "madeflow.nl",
}
_VIEWS = "orders.views.accounting_oauth"


def _connected(config: AccountingConfig, token_data: Any, **_kwargs: Any) -> bool:
    """Wat ``connect_exact`` doet bij één bekende administratie, zonder Exact."""
    config.credentials = {"division": "123", "division_bound": "123", "division_name": "Proef"}
    config.is_active = True
    return True


@override_settings(**CONFIGURED)
class AccountantConnectTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingSetupDraft.objects.create(
            tenant=self.tenant, package="exact", answers={}, route="accountant"
        )
        self.issued = inv.create_invite(
            tenant=self.tenant,
            email="boekhouder@example.com",
            steps=[STEP_REVENUE_VAT, STEP_MONEY],
            actor=self.user,
            may_connect=True,
        )
        self.token = self.issued.raw_token
        self.page = reverse("orders:setup_wizard_accountant", args=[self.token])
        self.browser = Client()

    def _start(self, browser: Client | None = None) -> str:
        """Start bij de boekhouder; geeft de state die naar Exact gaat."""
        resp = (browser or self.browser).post(
            reverse("orders:setup_wizard_accountant_connect", args=[self.token])
        )
        # Geen 302: de CSP (form-action 'self') zou die weigeren (proef op test 4 dec 2026).
        self.assertEqual(resp.status_code, 200, getattr(resp, "content", b"")[:300])
        url: str = resp.context["url"]
        self.assertTrue(url.startswith("https://start.exactonline.nl/"))
        self.assertContains(resp, 'http-equiv="refresh"')
        self.assertContains(resp, escape(url))
        return parse_qs(urlparse(url).query)["state"][0]

    def _callback(self, state: str) -> str:
        """Exact stuurt terug naar madeflow.nl; geeft het afrondadres op de bakkerij."""
        resp = Client().get(
            f"/oauth/callback/exact/?code=exact-code&state={state}", HTTP_HOST="madeflow.nl"
        )
        self.assertEqual(resp.status_code, 302)
        return str(urlparse(resp["Location"]).path + "?" + urlparse(resp["Location"]).query)

    def _finish(self, finish_url: str, browser: Client | None = None) -> Any:
        with (
            mock.patch(f"{_VIEWS}.exchange_exact_code", return_value={"access_token": "a"}),
            mock.patch(f"{_VIEWS}.connect_exact", side_effect=_connected) as linked,
            mock.patch("orders.services.providers.exact_rights.check_rights_after_connect"),
        ):
            resp = (browser or self.browser).get(finish_url)
        self.linked = linked
        return resp

    def test_pagina_toont_koppelen_zolang_er_niets_gekoppeld_is(self) -> None:
        resp = self.browser.get(self.page)
        self.assertContains(resp, "Inloggen en koppelen")
        self.assertContains(resp, "tot " + self.tenant.name)

    def test_start_zet_een_strikte_cookie_alleen_op_het_pad_van_de_boekhouder(self) -> None:
        self._start()
        cookie = self.browser.cookies[connect.COOKIE_NAME]
        self.assertEqual(cookie["path"], connect.COOKIE_PATH)
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertEqual(int(cookie["max-age"]), connect.COOKIE_SECONDS)

    def test_heel_de_weg_koppelt_op_slot(self) -> None:
        finish_url = self._callback(self._start())
        self.assertTrue(finish_url.startswith(connect.COOKIE_PATH))
        self.assertNotIn(self.token, finish_url)
        resp = self._finish(finish_url)
        self.assertRedirects(resp, f"{self.page}?gekoppeld=1", fetch_redirect_response=False)
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertTrue(config.approval_pending)
        self.assertTrue(config.is_active)
        # Er gaat niets naar Exact: het slot telt als inrichting die nog niet af is.
        self.assertEqual(provider_for(config).setup_missing(config)[0], APPROVAL_PENDING)
        self.assertEqual(self.linked.call_args.kwargs["actor"], None)
        self.assertEqual(resp.cookies[connect.COOKIE_NAME].value, "")
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="accountant_connected").exists()
        )
        page = self.browser.get(self.page)
        self.assertContains(page, "tot " + self.tenant.name + " de administratie heeft bevestigd")

    def test_andere_browser_kan_niet_afronden(self) -> None:
        finish_url = self._callback(self._start())
        stranger = Client()
        stranger.cookies[connect.COOKIE_NAME] = f"{self.token}:verzonnen"
        resp = self._finish(finish_url, browser=stranger)
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(AccountingConfig.objects.filter(tenant=self.tenant).exists())
        # De sleutel is verbrand: ook de goede browser kan daarna niet meer.
        self.assertEqual(self._finish(finish_url).status_code, 400)
        self.linked.assert_not_called()

    def test_zonder_cookie_niets(self) -> None:
        finish_url = self._callback(self._start())
        resp = self._finish(finish_url, browser=Client())
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(AccountingConfig.objects.filter(tenant=self.tenant).exists())

    def test_na_een_verzendpoging_koppelt_alleen_de_eigenaar(self) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", approval_pending=True, credentials={}
        )
        with mock.patch(f"{connect.__name__}.last_place", return_value=("123", "70")):
            resp = self.browser.post(
                reverse("orders:setup_wizard_accountant_connect", args=[self.token])
            )
        self.assertContains(resp, connect.OWNER_CONNECTS, status_code=400)
        self.assertNotIn(connect.COOKIE_NAME, resp.cookies)

    def test_uitnodiging_zonder_koppelen_geeft_geen_knop(self) -> None:
        self.issued.invite.may_connect = False
        self.issued.invite.save(update_fields=["may_connect"])
        self.assertEqual(self.browser.get(self.page).status_code, 404)
        resp = self.browser.post(
            reverse("orders:setup_wizard_accountant_connect", args=[self.token])
        )
        self.assertEqual(resp.status_code, 400)
        self.assertNotIn(connect.COOKIE_NAME, resp.cookies)

    def test_dode_code_kan_niet_starten(self) -> None:
        resp = self.browser.post(reverse("orders:setup_wizard_accountant_connect", args=["X" * 12]))
        self.assertEqual(resp.status_code, 404)

    def test_starten_kan_alleen_met_post(self) -> None:
        resp = self.browser.get(
            reverse("orders:setup_wizard_accountant_connect", args=[self.token])
        )
        self.assertEqual(resp.status_code, 405)

    def test_ingelogde_eigenaar_kan_een_boekhouderkoppeling_niet_claimen(self) -> None:
        """De gewone afronding (met gebruiker) pakt de geparkeerde code van een gast niet."""
        finish_url = self._callback(self._start())
        key = parse_qs(urlparse(finish_url).query)["k"][0]
        owner = Client()
        owner.force_login(self.user)
        resp = owner.get(reverse("orders:accounting_oauth_finish", args=["exact"]) + f"?k={key}")
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(AccountingConfig.objects.filter(tenant=self.tenant).exists())

    def test_kiezen_alleen_in_de_browser_die_koppelde(self) -> None:
        """V6d: meer administraties; de lijst staat op de pagina van deze browser, nergens anders."""
        office = [{"code": "111", "name": "Bakkerij Proef"}, {"code": "222", "name": "Ander"}]

        def must_choose(config: AccountingConfig, token_data: Any, **_kw: Any) -> bool:
            config.credentials = {"divisions": office, "division": ""}
            return False

        finish_url = self._callback(self._start())
        with (
            mock.patch(f"{_VIEWS}.exchange_exact_code", return_value={"access_token": "a"}),
            mock.patch(f"{_VIEWS}.connect_exact", side_effect=must_choose),
        ):
            resp = self.browser.get(finish_url)
        self.assertRedirects(resp, self.page, fetch_redirect_response=False)
        self.assertEqual(int(resp.cookies[connect.COOKIE_NAME]["max-age"]), connect.CHOICE_SECONDS)
        page = self.browser.get(self.page)
        self.assertContains(page, "Alleen jij ziet deze lijst")
        self.assertContains(page, "Ander (222)")
        stranger = Client()
        self.assertNotContains(stranger.get(self.page), "Ander (222)")
        choose_url = reverse("orders:setup_wizard_accountant_choose", args=[self.token])
        self.assertEqual(stranger.post(choose_url, {"division": "111"}).status_code, 400)
        with (
            mock.patch(f"{_VIEWS}.load_exact_ledgers"),
            mock.patch("orders.services.providers.exact_rights.check_rights_after_connect"),
        ):
            done = self.browser.post(choose_url, {"division": "111"})
        self.assertRedirects(done, f"{self.page}?gekoppeld=1", fetch_redirect_response=False)
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertEqual(config.credentials["division"], "111")
        self.assertNotIn("Ander", str(config.credentials))
        self.assertTrue(config.approval_pending)
