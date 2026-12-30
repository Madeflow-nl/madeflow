"""Integratietests voor het pincode-ontgrendel-scherm (HTTP-laag).

PLAN_KASSA_PINCODE_LOGIN COMMIT_4 (verwerken) + COMMIT_6a (lock-scherm). Subdomein-
routing zoals kassa/tests.py: expliciete `HTTP_HOST=kassa.<domain>`. De
service-logica is in tests_services_pin.py gedekt; hier het end-to-end HTTP-gedrag:
GET rendert het slot, POST logt in bij succes en her-rendert met fout/vergrendeld.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, enroll_device
from kassa.services.pin_auth import PIN_LOCKOUT_THRESHOLD, set_pin


@override_settings(ALLOWED_HOSTS=["*"])
class PinUnlockViewTests(MadeFlowTestCase):
    """/pin/unlock/ toont het slot (GET) en verwerkt de pincode (POST)."""

    TOKEN = "tok_view_balie_tablet"

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier_user = User.objects.create_user(
            username="cashier", password="cashierpass"  # noqa: S106
        )
        self.cashier = TenantStaff.objects.create(
            user=self.cashier_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
        )
        set_pin(self.cashier, "123456")
        enroll_device(self.tenant, self.cashier_user, self.TOKEN, label="Balie-tablet")

    def _client_with_device(self) -> Client:
        client = Client()
        client.cookies[DEVICE_TOKEN_COOKIE] = self.TOKEN
        return client

    def _is_logged_in_as(self, client: Client, user: User) -> bool:
        return client.session.get("_auth_user_id") == str(user.pk)

    # --- GET: het slot tonen -------------------------------------------------

    def test_get_op_vertrouwd_apparaat_toont_slot(self) -> None:
        resp = self._client_with_device().get("/pin/unlock/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("kassa/pin_unlock.html", [t.name for t in resp.templates])
        self.assertIn("Voer je pincode in", resp.content.decode())

    def test_get_zonder_vertrouwd_apparaat_naar_volledige_login(self) -> None:
        resp = Client().get("/pin/unlock/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/login/")

    # --- POST: verwerken -----------------------------------------------------

    def test_juiste_pin_logt_in_en_redirect_naar_landing(self) -> None:
        client = self._client_with_device()
        resp = client.post("/pin/unlock/", {"pin": "123456"}, HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/")
        self.assertTrue(self._is_logged_in_as(client, self.cashier_user))

    def test_onvertrouwd_apparaat_geen_login(self) -> None:
        client = Client()
        resp = client.post("/pin/unlock/", {"pin": "123456"}, HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/login/")
        self.assertIsNone(client.session.get("_auth_user_id"))

    def test_foute_pin_herrendert_met_resterende_pogingen(self) -> None:
        client = self._client_with_device()
        resp = client.post("/pin/unlock/", {"pin": "000000"}, HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Onjuiste pincode", resp.content.decode())
        self.assertIsNone(client.session.get("_auth_user_id"))

    def test_ongeldig_formaat_herrendert_met_fout(self) -> None:
        client = self._client_with_device()
        resp = client.post("/pin/unlock/", {"pin": "abc"}, HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("6 cijfers", resp.content.decode())
        self.assertIsNone(client.session.get("_auth_user_id"))

    def test_vergrendeld_na_te_veel_pogingen_toont_lock_scherm(self) -> None:
        client = self._client_with_device()
        for _ in range(PIN_LOCKOUT_THRESHOLD):
            client.post("/pin/unlock/", {"pin": "000000"}, HTTP_HOST=self.kassa_host)
        device = KassaTrustedDevice.objects.get(tenant=self.tenant)
        self.assertIsNotNone(device.unlock_locked_until)
        # GET toont nu het vergrendeld-scherm; juiste pin wordt geweigerd.
        resp = client.get("/pin/unlock/", HTTP_HOST=self.kassa_host)
        self.assertIn("Te veel pogingen", resp.content.decode())
        resp2 = client.post("/pin/unlock/", {"pin": "123456"}, HTTP_HOST=self.kassa_host)
        self.assertEqual(resp2.status_code, 200)
        self.assertIsNone(client.session.get("_auth_user_id"))

    def test_rem_per_bakkerij_toont_slot_bij_juiste_pincode(self) -> None:
        """Koude blik 22 okt: staat de rem per bakkerij aan, dan toont het scherm het
        slot, niet "Onjuiste pincode" bij een juiste pincode."""
        from django.core.cache import cache

        from kassa.services.pin_auth import TENANT_PIN_FAIL_THRESHOLD

        cache.set(f"kassa_pin_fail:{self.tenant.pk}", TENANT_PIN_FAIL_THRESHOLD, 600)
        client = self._client_with_device()
        resp = client.post("/pin/unlock/", {"pin": "123456"}, HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Te veel pogingen")
        self.assertContains(resp, "De pincode werkt over een kwartier weer")
        self.assertNotContains(resp, "Onjuiste pincode")
        self.assertFalse(self._is_logged_in_as(client, self.cashier_user))
