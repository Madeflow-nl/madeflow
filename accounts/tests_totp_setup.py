"""Tests voor de TOTP-fundering (COMMIT_06 / A2-1).

Bewijst dat de django-otp-fundering staat én **inert** is: het ``otp_totp``-model
is bruikbaar en de app is geïnstalleerd, maar er is nog geen 2FA-gate gewired
(enforcement = COMMIT_08). Na deze commit mag login-gedrag ongewijzigd zijn.
"""

from __future__ import annotations

from django.apps import apps
from django.conf import settings
from django_otp.plugins.otp_totp.models import TOTPDevice

from core.test_base import MadeFlowTestCase


class TotpFoundationTests(MadeFlowTestCase):
    """De TOTP-tabel en -app staan; er is nog geen verificatie-gate."""

    def test_otp_totp_app_is_installed(self) -> None:
        """De otp_totp-plugin is geregistreerd in INSTALLED_APPS."""
        self.assertTrue(apps.is_installed("django_otp"))
        self.assertTrue(apps.is_installed("django_otp.plugins.otp_totp"))

    def test_totp_device_can_be_created(self) -> None:
        """Het TOTPDevice-model is bruikbaar (tabel/migratie aanwezig)."""
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=False)
        self.assertIsNotNone(device.pk)
        self.assertEqual(TOTPDevice.objects.filter(user=self.user).count(), 1)

    def test_otp_middleware_wired(self) -> None:
        """Sinds COMMIT_08b zet OTPMiddleware request.user.is_verified (gate actief)."""
        self.assertIn("django_otp.middleware.OTPMiddleware", settings.MIDDLEWARE)
        self.assertIn("accounts.middleware_totp.TotpEnforcementMiddleware", settings.MIDDLEWARE)
