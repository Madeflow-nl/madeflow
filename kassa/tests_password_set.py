"""Integratietests voor het kassa set-wachtwoord-scherm (COMMIT_6b).

De security-kern (`render_staff_password_set`) is dezelfde als de
backoffice-variant; hier het kassa-host-gedrag: geldig/ongeldig/verlopen token,
zwak wachtwoord (`validate_password`), en tenant-isolatie.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser, User
from django.contrib.auth.tokens import default_token_generator
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.test import Client, RequestFactory, override_settings
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.middleware import TenantRoutingMiddleware
from core.models import Tenant, TenantStaff
from core.services.staff_forgot_token import staff_forgot_token_generator
from core.test_base import FrozenTimeMixin, MadeFlowTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class KassaPasswordSetViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        # De medewerker klikt op een mail-link en is nog niet ingelogd.
        self.client = Client()
        self.cashier = User.objects.create_user(username="cashier@test.nl", email="cashier@test.nl")
        self.cashier.set_unusable_password()
        self.cashier.save()
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )

    def _url(self, user: User, token: str) -> str:
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        return f"/wachtwoord-instellen/{uid}/{token}/"

    def test_geldig_token_get_toont_form(self) -> None:
        token = default_token_generator.make_token(self.cashier)
        resp = self.client.get(self._url(self.cashier, token), HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("kassa/password_set.html", [t.name for t in resp.templates])
        self.assertContains(resp, "Wachtwoord instellen")

    def test_geldig_token_post_zet_wachtwoord_en_logt_in(self) -> None:
        token = default_token_generator.make_token(self.cashier)
        resp = self.client.post(
            self._url(self.cashier, token),
            {"new_password1": "SterkW8woord!", "new_password2": "SterkW8woord!"},
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/")
        self.cashier.refresh_from_db()
        self.assertTrue(self.cashier.check_password("SterkW8woord!"))

    def test_ongeldig_token_geeft_400(self) -> None:
        resp = self.client.get(self._url(self.cashier, "invalid-token"), HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 400)
        self.cashier.refresh_from_db()
        self.assertFalse(self.cashier.has_usable_password())

    def test_verlopen_token_geeft_400(self) -> None:
        token = default_token_generator.make_token(self.cashier)
        with override_settings(PASSWORD_RESET_TIMEOUT=-1):
            resp = self.client.get(self._url(self.cashier, token), HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 400)

    def test_zwak_wachtwoord_herrendert_zonder_save(self) -> None:
        token = default_token_generator.make_token(self.cashier)
        resp = self.client.post(
            self._url(self.cashier, token),
            {"new_password1": "kort", "new_password2": "kort"},
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 200)
        self.cashier.refresh_from_db()
        self.assertFalse(self.cashier.has_usable_password())

    def test_token_tenant_a_faalt_op_kassa_host_b(self) -> None:
        # Cashier is staf van tenant A; zijn geldige token op de kassa-host van
        # tenant B -> 400 (geen staf daar, fail-closed; geen cross-tenant lek).
        Tenant.objects.create(
            name="Andere Bakkerij",
            slug="ander-pw",
            domain="anderbakkerij.nl",
            domain_verified=True,
        )
        TenantRoutingMiddleware.invalidate_cache()
        token = default_token_generator.make_token(self.cashier)
        resp = self.client.get(self._url(self.cashier, token), HTTP_HOST="kassa.anderbakkerij.nl")
        self.assertEqual(resp.status_code, 400)
        self.cashier.refresh_from_db()
        self.assertFalse(self.cashier.has_usable_password())

    def _post_sterk(self, url: str) -> HttpResponse:
        data = {"new_password1": "SterkW8woord!", "new_password2": "SterkW8woord!"}
        return cast(HttpResponse, self.client.post(url, data, HTTP_HOST=self.kassa_host))

    def _assert_geweigerd(self, resp: HttpResponse) -> None:
        self.assertEqual(resp.status_code, 400)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.cashier.refresh_from_db()
        self.assertFalse(self.cashier.has_usable_password())

    def test_gedeactiveerde_medewerker_geweigerd(self) -> None:
        TenantStaff.objects.filter(user=self.cashier, tenant=self.tenant).update(is_active=False)
        token = default_token_generator.make_token(self.cashier)
        self._assert_geweigerd(self._post_sterk(self._url(self.cashier, token)))

    def test_inactieve_gebruiker_geweigerd(self) -> None:
        token = default_token_generator.make_token(self.cashier)
        self.cashier.is_active = False
        self.cashier.save(update_fields=["is_active"])
        self._assert_geweigerd(self._post_sterk(self._url(self.cashier, token)))

    def test_zonder_bakkerij_geweigerd(self) -> None:
        from kassa.views_pin import password_set

        token = default_token_generator.make_token(self.cashier)
        uid = urlsafe_base64_encode(force_bytes(self.cashier.pk))
        request = RequestFactory().post(
            self._url(self.cashier, token),
            {"new_password1": "SterkW8woord!", "new_password2": "SterkW8woord!"},
        )
        request.tenant = None  # type: ignore[attr-defined]
        request.user = AnonymousUser()
        SessionMiddleware(lambda r: HttpResponse()).process_request(request)
        resp = cast(HttpResponse, password_set(request, uid, token))
        self.assertEqual(resp.status_code, 400)
        self.assertNotIn("_auth_user_id", request.session)
        self.cashier.refresh_from_db()
        self.assertFalse(self.cashier.has_usable_password())


@override_settings(ALLOWED_HOSTS=["*"])
class KassaPasswordSetForgotTokenTests(FrozenTimeMixin, MadeFlowTestCase):
    """Zelfde kern op de kassa-host: vergeten-token één uur, uitnodiging drie dagen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        self.client = Client()
        self.cashier = User.objects.create_user(
            username="kassa-vergeten@example.com", email="kassa-vergeten@example.com"
        )
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        uid = urlsafe_base64_encode(force_bytes(self.cashier.pk))
        self.url = f"/wachtwoord-instellen/{uid}/{{token}}/"

    def _na(self, minutes: int) -> Any:
        later = timezone.make_aware(self.FIXED_NOW) + timedelta(minutes=minutes)
        return patch("django.utils.timezone.now", return_value=later)

    def test_vers_vergeten_token_zet_wachtwoord(self) -> None:
        url = self.url.format(token=staff_forgot_token_generator.make_token(self.cashier))
        resp = self.client.post(
            url,
            {"new_password1": "SterkW8woord!", "new_password2": "SterkW8woord!"},
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 302)
        self.cashier.refresh_from_db()
        self.assertTrue(self.cashier.check_password("SterkW8woord!"))

    def test_vergeten_token_van_61_minuten_geweigerd(self) -> None:
        url = self.url.format(token=staff_forgot_token_generator.make_token(self.cashier))
        with self._na(61):
            resp = self.client.get(url, HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 400)

    def test_uitnodiging_van_twee_dagen_werkt_nog(self) -> None:
        gemaakt = self.FIXED_NOW - timedelta(days=2)
        with patch.object(default_token_generator, "_now", return_value=gemaakt):
            url = self.url.format(token=default_token_generator.make_token(self.cashier))
        with patch.object(default_token_generator, "_now", return_value=self.FIXED_NOW):
            resp = self.client.get(url, HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
