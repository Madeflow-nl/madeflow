"""Integratietests voor de kassa-login met "onthoud mij op dit apparaat".

PLAN_KASSA_PINCODE_LOGIN COMMIT_5. Subdomein-routing zoals kassa/tests.py
(`HTTP_HOST=kassa.<domain>`). Aangevinkt -> lange sessie + device-enroll +
Secure/HttpOnly-cookie; niet aangevinkt -> sessie weg bij browser-close, geen
enroll. De gedeelde backoffice-login (auth/login.html) blijft buiten beeld.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, REMEMBER_ME_SECONDS
from kassa.services.pin_auth import set_pin


@override_settings(ALLOWED_HOSTS=["*"])
class KassaLoginRememberMeTests(MadeFlowTestCase):
    """POST /login/ op het kassa-subdomein met/zonder onthoud-mij."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier_user = User.objects.create_user(
            username="cashier", password="cashierpass"  # noqa: S106
        )
        TenantStaff.objects.create(
            user=self.cashier_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
        )

    def _login(self, client: Client, remember: bool) -> Any:
        data = {"username": "cashier", "password": "cashierpass"}
        if remember:
            data["remember_me"] = "on"
        return client.post("/login/", data, HTTP_HOST=self.kassa_host)

    def test_get_toont_kassa_login_met_onthoud_mij(self) -> None:
        resp = Client().get("/login/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("kassa/login.html", [t.name for t in resp.templates])
        self.assertIn("Onthoud mij op dit apparaat", resp.content.decode())

    def test_remember_me_lange_sessie_en_device_enroll(self) -> None:
        client = Client()
        resp = self._login(client, remember=True)
        self.assertEqual(resp.status_code, 302)
        # Lange sessie (~90 dagen), niet tot browser-close.
        self.assertFalse(client.session.get_expire_at_browser_close())
        self.assertGreater(client.session.get_expiry_age(), REMEMBER_ME_SECONDS - 120)
        # Apparaat vertrouwd + Secure/HttpOnly cookie gezet.
        self.assertEqual(KassaTrustedDevice.objects.filter(tenant=self.tenant).count(), 1)
        cookie = resp.cookies[DEVICE_TOKEN_COOKIE]
        self.assertTrue(cookie["secure"])
        self.assertTrue(cookie["httponly"])
        self.assertTrue(cookie.value)

    def test_zonder_vinkje_geen_enroll_en_browser_close_sessie(self) -> None:
        client = Client()
        resp = self._login(client, remember=False)
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(client.session.get_expire_at_browser_close())
        self.assertEqual(KassaTrustedDevice.objects.filter(tenant=self.tenant).count(), 0)
        self.assertNotIn(DEVICE_TOKEN_COOKIE, resp.cookies)

    def test_token_in_cookie_is_de_hash_in_db_niet_het_ruwe(self) -> None:
        """Fail-closed: alleen de hash staat in de DB, niet het cookie-token."""
        from kassa.services.device_trust import hash_device_token

        client = Client()
        resp = self._login(client, remember=True)
        raw_token = resp.cookies[DEVICE_TOKEN_COOKIE].value
        device = KassaTrustedDevice.objects.get(tenant=self.tenant)
        self.assertNotEqual(device.device_token_hash, raw_token)
        self.assertEqual(device.device_token_hash, hash_device_token(raw_token))

    # --- On-ramp: na onthoud-mij meteen een pincode kiezen -------------------

    def test_cashier_zonder_pin_naar_pin_set(self) -> None:
        """Vertrouwd apparaat + nog geen pincode -> meteen pincode kiezen."""
        client = Client()
        resp = self._login(client, remember=True)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/pin/set/")
        # Apparaat is wél al vertrouwd (cookie + enroll), de on-ramp routeert alleen.
        self.assertTrue(resp.cookies[DEVICE_TOKEN_COOKIE].value)

    def test_cashier_met_pin_naar_landing(self) -> None:
        """Heeft al een pincode -> gewoon de kassa in, geen on-ramp."""
        set_pin(TenantStaff.objects.get(user=self.cashier_user, tenant=self.tenant), "123456")
        client = Client()
        resp = self._login(client, remember=True)
        self.assertEqual(resp["Location"], "/")

    def test_zonder_vinkje_geen_on_ramp(self) -> None:
        """Geen vertrouwd apparaat -> geen pincode nodig, gewoon de kassa in."""
        client = Client()
        resp = self._login(client, remember=False)
        self.assertEqual(resp["Location"], "/")

    def test_eigenaar_zonder_pin_ook_naar_pin_set(self) -> None:
        """Ook de eigenaar (eenmansbakkerij = zelf de kassa) krijgt de on-ramp."""
        # self.user is de owner (MadeFlowTestCase), wachtwoord 'testpass'.
        client = Client()
        resp = client.post(
            "/login/",
            {"username": "testuser", "password": "testpass", "remember_me": "on"},
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp["Location"], "/pin/set/")

    def test_eigenaar_met_pin_naar_landing(self) -> None:
        """Eigenaar die al een pincode heeft -> gewoon de kassa in."""
        set_pin(self.staff, "424242")  # self.staff = owner-staff
        client = Client()
        resp = client.post(
            "/login/",
            {"username": "testuser", "password": "testpass", "remember_me": "on"},
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp["Location"], "/")

    # --- Voordeur: vertrouwd apparaat toont het pin-scherm i.p.v. de login ----

    def test_login_op_vertrouwd_apparaat_naar_pin_scherm(self) -> None:
        """Niet-ingelogd + vertrouwd apparaat -> GET /login/ stuurt naar /pin/unlock/."""
        from kassa.services.device_trust import enroll_device

        enroll_device(self.tenant, self.cashier_user, "tok_voordeur")
        client = Client()
        client.cookies[DEVICE_TOKEN_COOKIE] = "tok_voordeur"
        resp = client.get("/login/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/pin/unlock/")

    def test_login_wachtwoord_param_blijft_volledige_login(self) -> None:
        """De 'inloggen met wachtwoord'-terugval (?wachtwoord=1) toont de login."""
        from kassa.services.device_trust import enroll_device

        enroll_device(self.tenant, self.cashier_user, "tok_voordeur2")
        client = Client()
        client.cookies[DEVICE_TOKEN_COOKIE] = "tok_voordeur2"
        resp = client.get("/login/?wachtwoord=1", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("kassa/login.html", [t.name for t in resp.templates])

    def test_login_onvertrouwd_apparaat_toont_login(self) -> None:
        """Zonder vertrouwd apparaat -> gewoon de volledige login (geen redirect)."""
        resp = Client().get("/login/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("kassa/login.html", [t.name for t in resp.templates])


@override_settings(ALLOWED_HOSTS=["*"])
class KassaLoginAlleenMedewerkersTests(MadeFlowTestCase):
    """BakteamROOD okt 2026 (BTR-2026-0003): de ``User`` is globaal, dus alleen een
    actieve medewerker van deze bakkerij logt in op de kassa en wordt vertrouwd."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

    def _login(self, username: str, password: str) -> Any:
        return Client().post(
            "/login/",
            {"username": username, "password": password, "remember_me": "on"},
            HTTP_HOST=self.kassa_host,
        )

    def _assert_geweigerd(self, resp: Any) -> None:
        self.assertEqual(resp.status_code, 200)
        self.assertIn("hoort niet bij de kassa", resp.content.decode())
        self.assertNotIn(DEVICE_TOKEN_COOKIE, resp.cookies)
        self.assertFalse(KassaTrustedDevice.objects.filter(tenant=self.tenant).exists())

    def test_webshopklant_zonder_staff_geweigerd(self) -> None:
        User.objects.create_user(username="klant", password="klantpass")  # noqa: S106
        self._assert_geweigerd(self._login("klant", "klantpass"))

    def test_inactieve_medewerker_geweigerd(self) -> None:
        user = User.objects.create_user(username="oud", password="oudpass")  # noqa: S106
        TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER, is_active=False
        )
        self._assert_geweigerd(self._login("oud", "oudpass"))

    def test_medewerker_van_andere_bakkerij_geweigerd(self) -> None:
        from core.models import Tenant

        ander = Tenant.objects.create(name="Ander", slug="ander")
        user = User.objects.create_user(username="elders", password="elderspass")  # noqa: S106
        TenantStaff.objects.create(user=user, tenant=ander, role=TenantStaff.ROLE_OWNER)
        self._assert_geweigerd(self._login("elders", "elderspass"))

    def test_superuser_zonder_staff_geweigerd(self) -> None:
        """De kassa vraagt geen 2FA; een superuser zonder medewerkersrol hier zou met
        alleen een wachtwoord in elke kassa komen (besluit 22 okt)."""
        User.objects.create_superuser(username="su", password="supass")  # noqa: S106
        self._assert_geweigerd(self._login("su", "supass"))
