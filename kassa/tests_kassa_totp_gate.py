"""ISO-2: de TOTP-gate geldt op de kassa-host voor een wachtwoordlogin, niet voor de pincode.

Voorheen was de hele kassa-host vrijgesteld: met alleen het wachtwoord van een
eigenaar met bevestigd TOTP-device kwam je bij klantgegevens, orderlijst en
terugbetaal-endpoints. Nu krijgt alleen een sessie uit pincode-ontgrendeling op
een vertrouwd toestel die vrijstelling.
"""

from __future__ import annotations

from django.test import Client, override_settings
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from core.middleware import TenantRoutingMiddleware
from core.test_base import MadeFlowTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, enroll_device
from kassa.services.pin_auth import set_pin


def _code(device: TOTPDevice) -> str:
    value = totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits)
    return str(value).zfill(device.digits)


@override_settings(ALLOWED_HOSTS=["*"], TOTP_ENFORCEMENT_ENABLED=True)
class KassaTotpGateTests(MadeFlowTestCase):
    TOKEN = "tok_kassa_totp_balie"

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.totp_active = True
        self.tenant.save(update_fields=["domain", "totp_active"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        self.device = TOTPDevice.objects.create(user=self.user, name="telefoon", confirmed=True)

    def _wachtwoordlogin(self) -> Client:
        client = Client()
        client.post(
            "/login/", {"username": "testuser", "password": "testpass"}, HTTP_HOST=self.kassa_host
        )
        return client

    def test_wachtwoordlogin_zonder_code_geblokkeerd(self) -> None:
        client = self._wachtwoordlogin()
        resp = client.get("/orders/api/list/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/account/2fa/verifieren/")
        # De verify- en herstelpagina renderen op de kassa-host.
        for pad in ("/account/2fa/verifieren/", "/account/2fa/herstelcode/"):
            self.assertEqual(client.get(pad, HTTP_HOST=self.kassa_host).status_code, 200)

    def test_na_code_op_kassa_host_wel_toegang(self) -> None:
        client = self._wachtwoordlogin()
        client.get("/orders/api/list/", HTTP_HOST=self.kassa_host)
        resp = client.post(
            "/account/2fa/verifieren/", {"code": _code(self.device)}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/orders/api/list/")
        resp = client.get("/orders/api/list/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)

    def test_pincode_op_vertrouwd_toestel_blijft_zonder_code(self) -> None:
        set_pin(self.staff, "246810")
        enroll_device(self.tenant, self.user, self.TOKEN, label="Balie")
        client = Client()
        client.cookies[DEVICE_TOKEN_COOKIE] = self.TOKEN
        resp = client.post("/pin/unlock/", {"pin": "246810"}, HTTP_HOST=self.kassa_host)
        self.assertEqual(resp["Location"], "/")
        resp = client.get("/orders/api/list/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)

    def test_onthoud_mij_vertrouwt_apparaat_pas_na_code(self) -> None:
        client = Client()
        resp = client.post(
            "/login/",
            {"username": "testuser", "password": "testpass", "remember_me": "on"},
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp["Location"], "/apparaat/vertrouwen/")
        self.assertNotIn(DEVICE_TOKEN_COOKIE, resp.cookies)
        resp = client.get("/apparaat/vertrouwen/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp["Location"], "/account/2fa/verifieren/")
        self.assertFalse(KassaTrustedDevice.objects.filter(tenant=self.tenant).exists())

        resp = client.post(
            "/account/2fa/verifieren/", {"code": _code(self.device)}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp["Location"], "/apparaat/vertrouwen/")
        resp = client.get("/apparaat/vertrouwen/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 302)
        self.assertIn(DEVICE_TOKEN_COOKIE, resp.cookies)
        self.assertEqual(KassaTrustedDevice.objects.filter(tenant=self.tenant).count(), 1)

    def test_vertrouwen_zonder_eigen_loginvraag_doet_niets(self) -> None:
        client = self._wachtwoordlogin()
        client.get("/orders/api/list/", HTTP_HOST=self.kassa_host)
        client.post(
            "/account/2fa/verifieren/", {"code": _code(self.device)}, HTTP_HOST=self.kassa_host
        )
        resp = client.get("/apparaat/vertrouwen/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp["Location"], "/")
        self.assertNotIn(DEVICE_TOKEN_COOKIE, resp.cookies)
        self.assertFalse(KassaTrustedDevice.objects.filter(tenant=self.tenant).exists())
