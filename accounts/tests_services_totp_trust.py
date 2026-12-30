"""Tests voor accounts/services/totp_trust.py (TOTP trusted-device cookie).

Borgt fail-closed: alleen een geldige, niet-verlopen, op de juiste user EN tenant
gerichte signed cookie telt als vertrouwd.
"""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import User
from django.http import HttpRequest
from django.test import RequestFactory, override_settings

from accounts.services.totp_trust import device_is_trusted, make_trust_token
from core.test_base import MadeFlowTestCase


class TotpTrustServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        from django_otp.plugins.otp_totp.models import TOTPDevice

        self.device = TOTPDevice.objects.create(user=self.user, name="2fa", confirmed=True)

    def _request_with_cookie(self, token: str | None) -> HttpRequest:
        request = RequestFactory().get("/orders/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        if token is not None:
            request.COOKIES[settings.TOTP_TRUST_COOKIE] = token
        return request

    def test_valid_token_is_trusted(self) -> None:
        token = make_trust_token(self.user, self.tenant.pk)
        self.assertTrue(device_is_trusted(self._request_with_cookie(token), self.user))

    def test_token_for_other_user_not_trusted(self) -> None:
        other = User.objects.create(username="other-trust-user")
        token = make_trust_token(other, self.tenant.pk)
        self.assertFalse(device_is_trusted(self._request_with_cookie(token), self.user))

    def test_token_for_other_tenant_not_trusted(self) -> None:
        token = make_trust_token(self.user, self.tenant.pk + 999)
        self.assertFalse(device_is_trusted(self._request_with_cookie(token), self.user))

    def test_missing_cookie_not_trusted(self) -> None:
        self.assertFalse(device_is_trusted(self._request_with_cookie(None), self.user))

    def test_tampered_cookie_not_trusted(self) -> None:
        self.assertFalse(
            device_is_trusted(self._request_with_cookie("not-a-valid-token"), self.user)
        )

    def test_expired_cookie_not_trusted(self) -> None:
        token = make_trust_token(self.user, self.tenant.pk)
        with override_settings(TOTP_TRUST_MAX_AGE=-1):
            self.assertFalse(device_is_trusted(self._request_with_cookie(token), self.user))


class TotpTrustDeviceBindingTests(MadeFlowTestCase):
    """B5 (BakteamROOD okt 2026): een 2FA-reset trekt elk vertrouwd apparaat in."""

    def setUp(self) -> None:
        super().setUp()
        from django_otp.plugins.otp_totp.models import TOTPDevice

        self.device = TOTPDevice.objects.create(user=self.user, name="2fa", confirmed=True)

    def _request(self, token: str) -> HttpRequest:
        request = RequestFactory().get("/orders/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.COOKIES[settings.TOTP_TRUST_COOKIE] = token
        return request

    def test_reset_trekt_vertrouwen_in(self) -> None:
        from django_otp.plugins.otp_totp.models import TOTPDevice

        token = make_trust_token(self.user, self.tenant.pk)
        self.assertTrue(device_is_trusted(self._request(token), self.user))
        TOTPDevice.objects.filter(user=self.user).delete()  # zoals de 2FA-reset
        self.assertFalse(device_is_trusted(self._request(token), self.user))
        # Opnieuw instellen geeft een nieuw device: het oude cookie blijft ongeldig.
        TOTPDevice.objects.create(user=self.user, name="2fa", confirmed=True)
        self.assertFalse(device_is_trusted(self._request(token), self.user))

    def test_oud_formaat_zonder_salt_niet_vertrouwd(self) -> None:
        from django.core import signing

        oud = signing.dumps(
            {
                "uid": self.user.pk,
                "tid": self.tenant.pk,
                "did": self.device.pk,
                "scope": "totp_trust",
            }
        )
        self.assertFalse(device_is_trusted(self._request(oud), self.user))

    def test_zonder_bevestigd_device_niet_vertrouwd(self) -> None:
        from django_otp.plugins.otp_totp.models import TOTPDevice

        TOTPDevice.objects.filter(user=self.user).update(confirmed=False)
        token = make_trust_token(self.user, self.tenant.pk)
        self.assertFalse(device_is_trusted(self._request(token), self.user))
