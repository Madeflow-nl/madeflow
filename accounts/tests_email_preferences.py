"""Tests voor de publieke token-afmeldpagina + magic-link doel-whitelist.

GET muteert niets (scanner-proof), POST voert de afmelding uit, elke faalreden
toont dezelfde neutrale pagina, en de lookup is tenant-scoped. De ratelimit-trip
geeft 403 (django-ratelimit block=True, zoals shop/tests_rate_limit.py).
"""

from __future__ import annotations

from uuid import uuid4

from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from accounts.views.tokens import make_shop_auto_login_token
from core.test_base import MadeFlowTestCase, TwoTenantTestCase


def _url(token: object, soort: str) -> str:
    # Pad-string i.p.v. reverse(): de route leeft in shop.urls, die per request
    # via de host-urlconf wordt geladen (niet altijd de test-ROOT_URLCONF).
    return f"/account/mail/afmelden/{token}/{soort}/"


@override_settings(ROOT_URLCONF="shop.urls")
class MailUnsubscribeViewTests(MadeFlowTestCase):
    """request.tenant valt terug op Tenant.first() = self.tenant (dev/testserver-host)."""

    def setUp(self) -> None:
        super().setUp()
        self.token = self.customer.email_pref_token

    def test_get_shows_confirm_and_does_not_mutate(self) -> None:
        resp = self.client.get(_url(self.token, "bak"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Afmelden voor bakherinneringen")
        self.customer.refresh_from_db()
        self.assertTrue(self.customer.baking_reminder_enabled)  # GET muteert niets

    def test_post_bak_disables_baking_reminder(self) -> None:
        resp = self.client.post(_url(self.token, "bak"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Je ontvangt geen bakherinneringen meer")
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.baking_reminder_enabled)

    def test_post_review_disables_review_request(self) -> None:
        resp = self.client.post(_url(self.token, "review"))
        self.assertEqual(resp.status_code, 200)
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.review_request_enabled)

    def test_post_bestelherinnering_clears_reminder_days(self) -> None:
        account_user = User.objects.create_user(username="klant-bh@test.nl", password="x")
        account = CustomerAccount.objects.create(
            user=account_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            reminder_days=[3],
        )
        resp = self.client.post(_url(self.token, "bestelherinnering"))
        self.assertEqual(resp.status_code, 200)
        account.refresh_from_db()
        self.assertEqual(account.reminder_days, [])

    def test_post_bestelherinnering_without_account_is_neutral(self) -> None:
        resp = self.client.post(_url(self.token, "bestelherinnering"))
        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, "niet (meer) geldig", status_code=400)

    def test_unknown_soort_is_neutral(self) -> None:
        resp = self.client.get(_url(self.token, "onbekend"))
        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, "niet (meer) geldig", status_code=400)

    def test_nonexistent_token_is_neutral(self) -> None:
        resp = self.client.get(_url(uuid4(), "bak"))
        self.assertEqual(resp.status_code, 400)

    def test_malformed_token_is_neutral(self) -> None:
        resp = self.client.get(_url("geen-geldige-uuid", "bak"))
        self.assertEqual(resp.status_code, 400)


class MailUnsubscribeTenantIsolationTests(TwoTenantTestCase):
    """Token van tenant A op host van tenant B -> neutrale pagina (geen data-lek)."""

    def test_token_on_own_host_works(self) -> None:
        resp = self.client.get(
            _url(self.customer.email_pref_token, "bak"),
            HTTP_HOST=self.tenant.get_shop_domain(),
        )
        self.assertEqual(resp.status_code, 200)

    def test_token_on_other_tenant_host_is_neutral(self) -> None:
        resp = self.client.get(
            _url(self.customer.email_pref_token, "bak"),
            HTTP_HOST=self.other_tenant.get_shop_domain(),
        )
        self.assertEqual(resp.status_code, 400)
        # zelfde neutrale pagina als een onbekend token
        self.assertContains(resp, "niet (meer) geldig", status_code=400)

    def test_get_on_other_tenant_host_does_not_mutate(self) -> None:
        self.client.get(
            _url(self.customer.email_pref_token, "bak"),
            HTTP_HOST=self.other_tenant.get_shop_domain(),
        )
        self.customer.refresh_from_db()
        self.assertTrue(self.customer.baking_reminder_enabled)


@override_settings(ROOT_URLCONF="shop.urls", RATELIMIT_ENABLE=True)
class MailUnsubscribeRateLimitTests(MadeFlowTestCase):
    def test_over_limit_blocked_with_403(self) -> None:
        url = _url(self.customer.email_pref_token, "bak")
        for _ in range(30):
            self.client.get(url)
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 403)


@override_settings(ROOT_URLCONF="shop.urls")
class MagicLinkDoelTests(MadeFlowTestCase):
    """shop_auto_login ?doel-whitelist: instellingen -> settings, anders products."""

    def setUp(self) -> None:
        super().setUp()
        self.client.logout()
        self.account_user = User.objects.create_user(username="magic@test.nl", password="x")
        CustomerAccount.objects.create(
            user=self.account_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def _auto_login_url(self, query: str = "") -> str:
        token = make_shop_auto_login_token(self.account_user.pk)
        return f"/account/auto-login/{token}/{query}"

    def test_doel_instellingen_redirects_to_settings(self) -> None:
        resp = self.client.get(self._auto_login_url("?doel=instellingen"))
        self.assertRedirects(resp, reverse("shop-settings"), fetch_redirect_response=False)

    def test_unknown_doel_falls_back_to_products(self) -> None:
        resp = self.client.get(self._auto_login_url("?doel=https://evil.com"))
        self.assertRedirects(resp, reverse("shop-products"), fetch_redirect_response=False)

    def test_no_doel_defaults_to_products(self) -> None:
        resp = self.client.get(self._auto_login_url())
        self.assertRedirects(resp, reverse("shop-products"), fetch_redirect_response=False)


@override_settings(ROOT_URLCONF="shop.urls")
class EmailPreferencesEndpointTests(MadeFlowTestCase):
    """DRF-endpoint /account/instellingen/email-voorkeuren/ (IsAuthenticated)."""

    URL = "/account/instellingen/email-voorkeuren/"

    def setUp(self) -> None:
        super().setUp()
        self.account_user = User.objects.create_user(username="prefs-ep@test.nl", password="x")
        self.account = CustomerAccount.objects.create(
            user=self.account_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            reminder_days=[2],
        )
        self.api = APIClient()

    def _payload(self, **overrides: object) -> dict[str, object]:
        base: dict[str, object] = {
            "reminder_days": [0, 4],
            "baking_reminder_enabled": False,
            "review_request_enabled": False,
        }
        base.update(overrides)
        return base

    def test_anonymous_rejected(self) -> None:
        resp = self.api.post(self.URL, self._payload(), format="json")
        self.assertIn(resp.status_code, (401, 403))
        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [2])  # niets gewijzigd

    def test_happy_path_schrijft_alle_drie(self) -> None:
        self.api.force_authenticate(self.account_user)
        resp = self.api.post(self.URL, self._payload(), format="json")
        self.assertEqual(resp.status_code, 200)
        self.account.refresh_from_db()
        self.customer.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [0, 4])
        self.assertFalse(self.customer.baking_reminder_enabled)
        self.assertFalse(self.customer.review_request_enabled)

    def test_invalid_days_400_zonder_save(self) -> None:
        self.api.force_authenticate(self.account_user)
        resp = self.api.post(self.URL, self._payload(reminder_days=[7]), format="json")
        self.assertEqual(resp.status_code, 400)
        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [2])

    def test_unknown_field_400(self) -> None:
        self.api.force_authenticate(self.account_user)
        resp = self.api.post(self.URL, self._payload(is_active=False), format="json")
        self.assertEqual(resp.status_code, 400)

    def test_logged_in_without_account_403(self) -> None:
        # self.user is staff zonder customeraccount
        self.api.force_authenticate(self.user)
        resp = self.api.post(self.URL, self._payload(), format="json")
        self.assertEqual(resp.status_code, 403)


class EmailPreferencesTenantIsolationTests(TwoTenantTestCase):
    URL = "/account/instellingen/email-voorkeuren/"

    def test_account_on_other_tenant_host_403(self) -> None:
        """Account op tenant A, request op host van tenant B -> 403."""
        user = User.objects.create_user(username="iso-prefs@test.nl", password="x")
        CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        api = APIClient()
        api.force_authenticate(user)
        resp = api.post(
            self.URL,
            {"reminder_days": [1], "baking_reminder_enabled": True, "review_request_enabled": True},
            format="json",
            HTTP_HOST=self.other_tenant.get_shop_domain(),
        )
        self.assertEqual(resp.status_code, 403)
