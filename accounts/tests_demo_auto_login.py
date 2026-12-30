"""Tests voor de gehardende demo_auto_login verifier (COMMIT_2).

Dekt: geldig demo-token logt in; ontbrekende/verkeerde scope, inactieve user,
superuser en ongeldig/verlopen token worden geweigerd met de verlopen-pagina.

De ratelimit (@ratelimit 30/m) is niet test-baar: RATELIMIT_ENABLE=False in
bakery_backoffice/settings/test.py maakt de decorator een no-op. De decorator
spiegelt shop_auto_login en is via code-review geborgd.
"""

from __future__ import annotations

from unittest import mock

from django.contrib.auth.models import User
from django.core import signing
from django.test import override_settings
from django.urls import reverse

from accounts.services.demo_login import make_demo_login_token
from core.models import Tenant
from core.test_base import MadeFlowTestCase


@override_settings(PLATFORM_SUPPORT_EMAIL="support@example.com")
class DemoAutoLoginTests(MadeFlowTestCase):
    """Auth-guards op demo_auto_login: scope, is_active, superuser, max_age."""

    def setUp(self) -> None:
        super().setUp()
        # MadeFlowTestCase logt self.user in; uitloggen zodat we de
        # demo-login-flow op een schone sessie testen.
        self.client.logout()

    def _url(self, token: str) -> str:
        return reverse("demo_auto_login", kwargs={"token": token})

    def _is_logged_in(self) -> bool:
        return "_auth_user_id" in self.client.session

    def _token(self, user: User, iid: int | None = None) -> str:
        return make_demo_login_token(user, self.tenant, invite_id=iid)

    def test_valid_demo_token_logs_in(self) -> None:
        """Geldig demo-token (actieve niet-superuser) -> ingelogd, redirect naar /."""
        token = self._token(self.user)
        resp = self.client.get(self._url(token))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/")
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.user.pk)

    def test_token_without_scope_rejected(self) -> None:
        """Token zonder scope -> verlopen-pagina, geen login."""
        token = signing.dumps({"uid": self.user.pk})
        resp = self.client.get(self._url(token))
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self._is_logged_in())

    def test_token_with_shop_scope_rejected(self) -> None:
        """Token met scope 'shop' -> geweigerd voor demo-login."""
        token = signing.dumps({"uid": self.user.pk, "scope": "shop"})
        resp = self.client.get(self._url(token))
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self._is_logged_in())

    def test_inactive_user_rejected(self) -> None:
        """Inactieve user -> geweigerd."""
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        token = self._token(self.user)
        resp = self.client.get(self._url(token))
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self._is_logged_in())

    def test_superuser_rejected(self) -> None:
        """Superuser-token -> geweigerd (geen demo-login als superuser)."""
        su = User.objects.create_superuser(
            username="super", email="super@example.com", password="x"
        )
        token = self._token(su)
        resp = self.client.get(self._url(token))
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self._is_logged_in())

    def test_invalid_token_shows_expired_page(self) -> None:
        """Ongeldig (getampered) token -> verlopen-pagina met mailto."""
        resp = self.client.get(self._url("tampered.invalid.token"))
        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, "verlopen of ongeldig", status_code=400)
        self.assertContains(resp, "mailto:support@example.com", status_code=400)
        self.assertFalse(self._is_logged_in())

    @override_settings(PLATFORM_SUPPORT_EMAIL="")
    def test_expired_page_zonder_supportadres_geen_mailto(self) -> None:
        """Zonder platformcontact geen mailto naar een vast adres."""
        resp = self.client.get(self._url("tampered.invalid.token"))
        self.assertContains(resp, "verlopen of ongeldig", status_code=400)
        self.assertNotContains(resp, "mailto:", status_code=400)

    def test_expired_token_shows_expired_page(self) -> None:
        """Verlopen token (SignatureExpired) -> verlopen-pagina, geen login."""
        token = self._token(self.user)
        with mock.patch(
            "django.core.signing.loads",
            side_effect=signing.SignatureExpired("expired"),
        ):
            resp = self.client.get(self._url(token))
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self._is_logged_in())

    # ── COMMIT_07b: backoffice-event vuren bij geslaagde login ──

    def test_valid_login_records_backoffice_event(self) -> None:
        """Geldige demo-login met invite-id -> één 'backoffice'-meter-event."""
        from core.models import DemoInvite, DemoInviteEvent

        invite = DemoInvite.objects.create(tenant=self.tenant, recipient_email="r@x.nl")
        token = self._token(self.user, invite.pk)
        resp = self.client.get(self._url(token))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(invite.events.filter(type=DemoInviteEvent.Type.BACKOFFICE).count(), 1)

    def test_cross_tenant_iid_records_no_event(self) -> None:
        """Misbruik: login slaagt, maar een iid van een andere tenant levert geen event."""
        from core.models import DemoInvite, DemoInviteEvent

        other = Tenant.objects.create(name="Ander", slug="ander-demo")
        foreign = DemoInvite.objects.create(tenant=other, recipient_email="r@x.nl")
        token = self._token(self.user, foreign.pk)
        resp = self.client.get(self._url(token))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(DemoInviteEvent.objects.count(), 0)

    # ── ISO-3: tenant- en wachtwoordbinding ──

    def test_ongebonden_token_geweigerd(self) -> None:
        """Oud tokenformaat zonder tenant/wachtwoordstand werkt niet meer."""
        token = signing.dumps({"uid": self.user.pk, "scope": "demo"})
        resp = self.client.get(self._url(token))
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self._is_logged_in())

    def test_token_van_andere_tenant_geweigerd(self) -> None:
        """Token voor tenant B logt niet in op de host van tenant A."""
        other = Tenant.objects.create(name="Andere Bakkerij", slug="andere-bakkerij")
        token = make_demo_login_token(self.user, other)
        resp = self.client.get(self._url(token))
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self._is_logged_in())

    def test_token_sterft_na_wachtwoordwijziging(self) -> None:
        """Wie na de uitnodiging een eigen wachtwoord kiest, maakt de link ongeldig."""
        token = self._token(self.user)
        self.user.set_password("Een-Nieuw-Wachtwoord-77")
        self.user.save()
        resp = self.client.get(self._url(token))
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self._is_logged_in())
