"""Poorten van de route waarop een medewerker een wachtwoord instelt.

Alleen een actieve medewerker van DEZE bakkerij komt binnen. Een gedeactiveerde
medewerker, een inactieve gebruiker, een verzoek zonder bakkerij en een medewerker
van een andere bakkerij krijgen dezelfde 400 en geen sessie.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser, User
from django.contrib.auth.tokens import default_token_generator
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.test import Client, RequestFactory
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from accounts.views.backoffice_crud import backoffice_password_set
from core.models import TenantStaff
from core.services.staff_forgot_token import staff_forgot_token_generator
from core.test_base import FrozenTimeMixin, TwoTenantTestCase

STERK = "SterkW8woord!"


class PasswordSetGatesTest(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.host = f"backoffice.{self.TENANT_DOMAIN}"
        self.other_host = f"backoffice.{self.OTHER_DOMAIN}"
        # De medewerker klikt op een link uit de mail en is nog niet ingelogd.
        self.anon = Client()
        self.member = User.objects.create_user(
            username="poort@example.com", email="poort@example.com"
        )
        self.member.set_unusable_password()
        self.member.save()
        self.member_staff = TenantStaff.objects.create(
            user=self.member, tenant=self.tenant, role=TenantStaff.ROLE_BAKER
        )

    def _url(self) -> str:
        uid = urlsafe_base64_encode(force_bytes(self.member.pk))
        token = default_token_generator.make_token(self.member)
        return f"/account/wachtwoord-instellen/{uid}/{token}/"

    def _post(self, host: str) -> HttpResponse:
        return cast(
            HttpResponse,
            self.anon.post(
                self._url(), {"new_password1": STERK, "new_password2": STERK}, HTTP_HOST=host
            ),
        )

    def _assert_geweigerd(self, response: HttpResponse) -> None:
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("_auth_user_id", self.anon.session)
        self.member.refresh_from_db()
        self.assertFalse(self.member.has_usable_password())

    def test_actieve_medewerker_stelt_in_en_is_binnen(self) -> None:
        self.assertEqual(self.anon.get(self._url(), HTTP_HOST=self.host).status_code, 200)
        response = self._post(self.host)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.anon.session["_auth_user_id"], str(self.member.pk))
        self.member.refresh_from_db()
        self.assertTrue(self.member.check_password(STERK))

    def test_gedeactiveerde_medewerker_geweigerd(self) -> None:
        self.member_staff.is_active = False
        self.member_staff.save(update_fields=["is_active"])
        self.assertEqual(self.anon.get(self._url(), HTTP_HOST=self.host).status_code, 400)
        self._assert_geweigerd(self._post(self.host))

    def test_inactieve_gebruiker_geweigerd(self) -> None:
        # Token eerst maken: het hangt niet aan is_active, de poort moet het tegenhouden.
        url = self._url()
        self.member.is_active = False
        self.member.save(update_fields=["is_active"])
        response = self.anon.post(
            url, {"new_password1": STERK, "new_password2": STERK}, HTTP_HOST=self.host
        )
        self._assert_geweigerd(cast(HttpResponse, response))

    def test_medewerker_van_andere_bakkerij_geweigerd(self) -> None:
        self.assertEqual(self.anon.get(self._url(), HTTP_HOST=self.other_host).status_code, 400)
        self._assert_geweigerd(self._post(self.other_host))

    def test_zelfde_melding_bij_elke_weigering(self) -> None:
        self.member_staff.is_active = False
        self.member_staff.save(update_fields=["is_active"])
        inactief = self.anon.get(self._url(), HTTP_HOST=self.host)
        andere = self.anon.get(self._url(), HTTP_HOST=self.other_host)
        self.assertEqual(inactief.context["error"], "Ongeldige link.")
        self.assertEqual(andere.context["error"], "Ongeldige link.")

    def test_zonder_bakkerij_geweigerd(self) -> None:
        uid = urlsafe_base64_encode(force_bytes(self.member.pk))
        token = default_token_generator.make_token(self.member)
        request = RequestFactory().post(
            f"/account/wachtwoord-instellen/{uid}/{token}/",
            {"new_password1": STERK, "new_password2": STERK},
        )
        request.tenant = None  # type: ignore[attr-defined]
        request.user = AnonymousUser()
        SessionMiddleware(lambda r: HttpResponse()).process_request(request)
        response = cast(HttpResponse, backoffice_password_set(request, uid, token))
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("_auth_user_id", request.session)
        self.member.refresh_from_db()
        self.assertFalse(self.member.has_usable_password())


class PasswordSetForgotTokenTest(FrozenTimeMixin, TwoTenantTestCase):
    """De instelroute neemt naast de uitnodiging het vergeten-token aan, één uur lang."""

    def setUp(self) -> None:
        super().setUp()
        self.host = f"backoffice.{self.TENANT_DOMAIN}"
        self.anon = Client()
        self.member = User.objects.create_user(
            username="vergeten@example.com", email="vergeten@example.com", password="OudW8woord!"
        )
        TenantStaff.objects.create(
            user=self.member, tenant=self.tenant, role=TenantStaff.ROLE_BAKER
        )
        self.uid = urlsafe_base64_encode(force_bytes(self.member.pk))

    def _url(self, token: str) -> str:
        return f"/account/wachtwoord-instellen/{self.uid}/{token}/"

    def _na(self, minutes: int) -> Any:
        later = timezone.make_aware(self.FIXED_NOW) + timedelta(minutes=minutes)
        return patch("django.utils.timezone.now", return_value=later)

    def test_vers_vergeten_token_stelt_in_en_is_daarna_op(self) -> None:
        url = self._url(staff_forgot_token_generator.make_token(self.member))
        self.assertEqual(self.anon.get(url, HTTP_HOST=self.host).status_code, 200)
        response = self.anon.post(
            url, {"new_password1": STERK, "new_password2": STERK}, HTTP_HOST=self.host
        )
        self.assertEqual(response.status_code, 302)
        self.member.refresh_from_db()
        self.assertTrue(self.member.check_password(STERK))
        # Tweede keer dezelfde link: het wachtwoord is gewijzigd, het token is op.
        self.assertEqual(Client().get(url, HTTP_HOST=self.host).status_code, 400)

    def test_vergeten_token_van_61_minuten_geweigerd(self) -> None:
        url = self._url(staff_forgot_token_generator.make_token(self.member))
        with self._na(59):
            self.assertEqual(self.anon.get(url, HTTP_HOST=self.host).status_code, 200)
        with self._na(61):
            response = self.anon.post(
                url, {"new_password1": STERK, "new_password2": STERK}, HTTP_HOST=self.host
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.context["error"], "Ongeldige of verlopen link.")
        self.assertNotIn("_auth_user_id", self.anon.session)
        self.member.refresh_from_db()
        self.assertTrue(self.member.check_password("OudW8woord!"))

    def test_vergeten_token_op_andere_bakkerij_geweigerd(self) -> None:
        url = self._url(staff_forgot_token_generator.make_token(self.member))
        response = self.anon.get(url, HTTP_HOST=f"backoffice.{self.OTHER_DOMAIN}")
        self.assertEqual(response.status_code, 400)

    def test_uitnodiging_van_twee_dagen_werkt_nog(self) -> None:
        # Het uitnodigingstoken rekent met zijn eigen klok (`_now`); zet die vast.
        gemaakt = self.FIXED_NOW - timedelta(days=2)
        with patch.object(default_token_generator, "_now", return_value=gemaakt):
            url = self._url(default_token_generator.make_token(self.member))
        with patch.object(default_token_generator, "_now", return_value=self.FIXED_NOW):
            response = self.anon.get(url, HTTP_HOST=self.host)
        self.assertEqual(response.status_code, 200)
