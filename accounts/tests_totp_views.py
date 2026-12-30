"""Tests voor de TOTP-views (COMMIT_07 / A2-2): enroll + verify.

Form-validatie staat in ``tests_forms.py`` (TotpCodeFormTests), de service-laag in
``tests_services_totp.py``. Hier de HTTP-laag, inclusief het misbruikscenario
(foute code → geen bevestiging/verificatie). Geen enforcement-gate in deze commit.
"""

from __future__ import annotations

from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django.utils.html import escape
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import TotpRecoveryCode
from accounts.services.totp_recovery import generate_codes
from core.models import ActivityLog, TenantStaff
from core.test_base import MadeFlowTestCase


def _valid_token(device: TOTPDevice) -> str:
    """De actuele geldige TOTP-code voor ``device`` (zelfde window als verify)."""
    value = totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits)
    return str(value).zfill(device.digits)


class TotpEnrollViewTests(MadeFlowTestCase):
    """Enroll-view: QR tonen + bevestigen."""

    def test_get_shows_qr(self) -> None:
        response = self.client.get(reverse("totp-enroll"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data:image/svg+xml")

    def test_get_codeveld_wordt_zes_vakjes_en_blijft_een_gewoon_veld(self) -> None:
        """Eén veld `code` in de pagina; het script maakt er zes vakjes van, zonder script werkt het veld."""
        response = self.client.get(reverse("totp-enroll"))
        self.assertContains(response, 'name="code"', count=1)
        self.assertContains(response, "data-code-vakjes", count=1)
        self.assertContains(response, 'js/code-vakjes.js" defer', count=1)
        self.assertContains(response, 'autocomplete="one-time-code"', count=1)

    def test_get_bevat_de_app_link_precies_een_keer(self) -> None:
        """De link die de app direct opent staat in de pagina, en nergens dubbel (NL-15)."""
        response = self.client.get(reverse("totp-enroll"))
        uri = response.context["provisioning_uri"]
        self.assertTrue(uri.startswith("otpauth://totp/"))
        self.assertContains(response, f'href="{escape(uri)}"', count=1)
        self.assertContains(response, escape(uri), count=1)

    def test_post_valid_code_confirms_shows_codes_and_logs(self) -> None:
        self.client.get(reverse("totp-enroll"))  # maakt het inschrijf-device
        device = TOTPDevice.objects.get(user=self.user, confirmed=False)
        response = self.client.post(reverse("totp-enroll"), {"code": _valid_token(device)})
        # Succes toont de herstelcodes-pagina (geen redirect).
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Bewaar je herstelcodes")
        device.refresh_from_db()
        self.assertTrue(device.confirmed)
        self.assertIn(DEVICE_ID_SESSION_KEY, self.client.session)
        self.assertEqual(TotpRecoveryCode.objects.filter(user=self.user).count(), 10)
        self.assertTrue(
            ActivityLog.objects.filter(action="totp_enrolled", actor=self.user).exists()
        )

    def test_post_wrong_code_does_not_confirm(self) -> None:
        self.client.get(reverse("totp-enroll"))
        response = self.client.post(reverse("totp-enroll"), {"code": "000000"})
        self.assertEqual(response.status_code, 200)
        device = TOTPDevice.objects.get(user=self.user, confirmed=False)
        self.assertFalse(device.confirmed)
        self.assertContains(response, "Code klopt niet of is verlopen. Probeer het opnieuw.")

    def test_post_wrong_code_meldt_in_de_taal_van_de_medewerker(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            language_preference="en"
        )
        self.client.get(reverse("totp-enroll"))
        response = self.client.post(reverse("totp-enroll"), {"code": "000000"})
        self.assertContains(response, "That code is incorrect or has expired. Try again.")
        self.assertNotContains(response, "Code klopt niet")
        self.assertFalse(TOTPDevice.objects.filter(user=self.user, confirmed=True).exists())

    def test_enrolled_user_cannot_see_qr_again(self) -> None:
        """2FA-bypass dicht: al ingeschreven -> redirect naar verify, geen QR (secret)."""
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        response = self.client.get(reverse("totp-enroll"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], reverse("totp-verify"))


class TotpVerifyViewTests(MadeFlowTestCase):
    """Verify-view: code → sessie geverifieerd."""

    def test_get_codeveld_wordt_zes_vakjes_en_blijft_een_gewoon_veld(self) -> None:
        """Ook bij het inloggen: één veld `code`, het script maakt er zes vakjes van."""
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        response = self.client.get(reverse("totp-verify"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="code"', count=1)
        self.assertContains(response, "data-code-vakjes", count=1)
        self.assertContains(response, 'js/code-vakjes.js" defer', count=1)

    def test_post_valid_code_marks_session(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        response = self.client.post(reverse("totp-verify"), {"code": _valid_token(device)})
        self.assertEqual(response.status_code, 302)
        self.assertIn(DEVICE_ID_SESSION_KEY, self.client.session)

    def test_post_wrong_code_not_verified(self) -> None:
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        response = self.client.post(reverse("totp-verify"), {"code": "000000"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(DEVICE_ID_SESSION_KEY, self.client.session)
        self.assertContains(response, "Code klopt niet")


class TotpRecoveryLoginViewTests(MadeFlowTestCase):
    """Recovery-login: herstelcode → sessie geverifieerd."""

    def test_valid_recovery_code_logs_in(self) -> None:
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        codes = generate_codes(self.user)
        response = self.client.post(reverse("totp-recovery-login"), {"code": codes[0]})
        self.assertEqual(response.status_code, 302)
        self.assertIn(DEVICE_ID_SESSION_KEY, self.client.session)
        self.assertTrue(
            ActivityLog.objects.filter(action="totp_recovery_used", actor=self.user).exists()
        )

    def test_used_recovery_code_rejected(self) -> None:
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        codes = generate_codes(self.user)
        self.client.post(reverse("totp-recovery-login"), {"code": codes[0]})
        # tweede keer dezelfde code -> geweigerd
        response = self.client.post(reverse("totp-recovery-login"), {"code": codes[0]})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ongeldig of al gebruikt")

    @override_settings(RATELIMIT_ENABLE=True)
    def test_recovery_login_geratelimit_na_5_pogingen(self) -> None:
        """Wie het wachtwoord heeft, kan de herstelcode niet brute-forcen (5/uur)."""
        cache.clear()
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        url = reverse("totp-recovery-login")
        for _ in range(5):
            resp = self.client.post(url, {"code": "00000000-00000000"})
            self.assertEqual(resp.status_code, 200)  # afgewezen, nog niet geblokt
        # 6e poging binnen het uur -> dichtgeratelimit
        resp = self.client.post(url, {"code": "00000000-00000000"})
        self.assertEqual(resp.status_code, 403)
        cache.clear()
