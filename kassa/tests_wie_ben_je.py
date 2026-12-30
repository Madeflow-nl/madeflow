""""Wie ben je?"-tegels voor het pinpad (PLAN_KEUZELIJSTEN COMMIT_24, anker K5b).

Eerst de eigen tegel, dan de pincode; de pincode telt alleen bij die naam. Lockout per
toestel en de rem per bakkerij blijven gelden.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import Tenant, TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, enroll_device
from kassa.services.pin_auth import set_pin

URL = "/pin/unlock/"


@override_settings(ALLOWED_HOSTS=["*"])
class WieBenJeTests(TwoTenantTestCase):
    TOKEN = "tok_wie_ben_je"

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        self.anna = self._medewerker(self.tenant, "anna", "Anna", "Bos", "111111")
        self.bram = self._medewerker(self.tenant, "bram", "Bram", "Eik", "222222")
        self.zonder = self._medewerker(self.tenant, "chris", "Chris", "", None)
        self.vreemd = self._medewerker(self.other_tenant, "vera", "Vera", "", "333333")
        enroll_device(self.tenant, self.anna.user, self.TOKEN, label="Balie")

    def _medewerker(
        self, tenant: Tenant, username: str, voornaam: str, achternaam: str, pin: str | None
    ) -> TenantStaff:
        user = User.objects.create_user(
            username=username,
            password="pw",
            first_name=voornaam,
            last_name=achternaam,  # noqa: S106
        )
        staff = TenantStaff.objects.create(user=user, tenant=tenant, role=TenantStaff.ROLE_CASHIER)
        if pin:
            set_pin(staff, pin)
        return staff

    def _toestel(self) -> Client:
        client = Client()
        client.cookies[DEVICE_TOKEN_COOKIE] = self.TOKEN
        return client

    def _ingelogd(self, client: Client) -> str | None:
        return client.session.get("_auth_user_id")

    def test_tegels_alleen_met_pincode_en_van_de_eigen_zaak(self) -> None:
        html = self._toestel().get(URL, HTTP_HOST=self.host).content.decode()

        self.assertIn("Wie ben je?", html)
        self.assertIn(f"?wie={self.anna.pk}", html)
        self.assertIn(f"?wie={self.bram.pk}", html)
        self.assertNotIn("Chris", html)
        self.assertNotIn("Vera", html)

    def test_onvertrouwd_toestel_ziet_geen_namen(self) -> None:
        resp = Client().get(URL, HTTP_HOST=self.host)

        self.assertEqual((resp.status_code, resp["Location"]), (302, "/login/"))

    def test_gekozen_tegel_toont_het_pinpad_bij_die_naam(self) -> None:
        html = self._toestel().get(f"{URL}?wie={self.bram.pk}", HTTP_HOST=self.host)
        tekst = html.content.decode()

        self.assertIn("Pincode Bram", tekst)
        self.assertIn(f'name="staff_id" value="{self.bram.pk}"', tekst)

    def test_tegel_van_een_andere_zaak_toont_weer_de_tegels(self) -> None:
        tekst = (
            self._toestel().get(f"{URL}?wie={self.vreemd.pk}", HTTP_HOST=self.host).content.decode()
        )

        self.assertIn("Wie ben je?", tekst)
        self.assertNotIn("Vera", tekst)

    def test_juiste_naam_en_pincode_logt_in(self) -> None:
        client = self._toestel()
        resp = client.post(URL, {"pin": "222222", "staff_id": self.bram.pk}, HTTP_HOST=self.host)

        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self._ingelogd(client), str(self.bram.user.pk))

    def test_pincode_van_een_collega_bij_de_verkeerde_naam_weigert_en_telt_mee(self) -> None:
        client = self._toestel()
        client.post(URL, {"pin": "111111", "staff_id": self.bram.pk}, HTTP_HOST=self.host)

        self.assertIsNone(self._ingelogd(client))
        toestel = KassaTrustedDevice.objects.get(tenant=self.tenant, label="Balie")
        self.assertEqual(toestel.failed_unlock_attempts, 1)

    def test_staff_id_van_een_andere_zaak_weigert_en_telt_mee(self) -> None:
        client = self._toestel()
        client.post(URL, {"pin": "333333", "staff_id": self.vreemd.pk}, HTTP_HOST=self.host)

        self.assertIsNone(self._ingelogd(client))
        toestel = KassaTrustedDevice.objects.get(tenant=self.tenant, label="Balie")
        self.assertEqual(toestel.failed_unlock_attempts, 1)

    def test_zonder_naam_werkt_de_pincode_zoals_voorheen(self) -> None:
        client = self._toestel()
        client.post(URL, {"pin": "111111"}, HTTP_HOST=self.host)

        self.assertEqual(self._ingelogd(client), str(self.anna.user.pk))
