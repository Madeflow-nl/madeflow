"""Superuser zonder bevestigd 2FA-apparaat kan niet zelf koppelen (PLAN_BEHEERTOEGANG_DICHTZETTEN).

Wie het wachtwoord van zo'n account heeft, zou anders zijn eigen telefoon koppelen en binnen
zijn. Eigenaren en medewerkers houden het zelf koppelen (onboarding).
"""

from __future__ import annotations

from django.urls import reverse
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.services.totp import mag_zelf_koppelen
from core.test_base import MadeFlowTestCase


def _code(device: TOTPDevice) -> str:
    return str(totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits)).zfill(
        device.digits
    )


class MagZelfKoppelenTests(MadeFlowTestCase):
    def test_superuser_zonder_apparaat_mag_niet(self) -> None:
        self.user.is_superuser = True
        self.assertFalse(mag_zelf_koppelen(self.user))

    def test_superuser_met_bevestigd_apparaat_mag(self) -> None:
        self.user.is_superuser = True
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        self.assertTrue(mag_zelf_koppelen(self.user))

    def test_eigenaar_zonder_apparaat_mag(self) -> None:
        self.assertFalse(self.user.is_superuser)
        self.assertTrue(mag_zelf_koppelen(self.user))


class SuperuserKoppelpaginaTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])

    def test_get_toont_geen_qr_maar_uitleg(self) -> None:
        with self.assertLogs("accounts.views.totp", level="WARNING") as log:
            response = self.client.get(reverse("totp-enroll"))
        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, "data:image/svg+xml", status_code=403)
        self.assertNotContains(response, "otpauth://", status_code=403)
        self.assertContains(response, "maak_superuser", status_code=403)
        self.assertIn(
            f"beveiliging_superuser_koppelen_geweigerd gebruiker={self.user.pk}", log.output[0]
        )
        self.assertFalse(TOTPDevice.objects.filter(user=self.user).exists())

    def test_post_met_geldige_code_bevestigt_niets(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=False)
        with self.assertLogs("accounts.views.totp", level="WARNING"):
            response = self.client.post(reverse("totp-enroll"), {"code": _code(device)})
        self.assertEqual(response.status_code, 403)
        device.refresh_from_db()
        self.assertFalse(device.confirmed)

    def test_bestaand_onbevestigd_apparaat_wordt_niet_getoond(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=False)
        with self.assertLogs("accounts.views.totp", level="WARNING"):
            response = self.client.get(reverse("totp-enroll"))
        self.assertNotContains(response, device.key, status_code=403)

    def test_eigenaar_ziet_de_qr_nog(self) -> None:
        self.user.is_superuser = False
        self.user.save(update_fields=["is_superuser"])
        response = self.client.get(reverse("totp-enroll"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data:image/svg+xml")
