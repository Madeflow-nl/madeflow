"""Hercontrole 2FA (ADR-0018, besluit 4a): service en view."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.services.hercontrole import SESSIE_SLEUTEL, bevestig, is_vers, vergeet
from accounts.views.hercontrole import vereist_verse_2fa
from core.test_base import MadeFlowTestCase


def _code(device: TOTPDevice) -> str:
    return str(totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits)).zfill(
        device.digits
    )


class HercontroleServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)

    def _request(self) -> object:
        request = RequestFactory().post("/")
        request.user = self.user
        request.session = self.client.session
        return request

    def test_juiste_code_maakt_de_sessie_vijf_minuten_vers(self) -> None:
        request = self._request()
        self.assertTrue(bevestig(request, _code(self.device)))  # type: ignore[arg-type]
        self.assertTrue(is_vers(request))  # type: ignore[arg-type]
        later = timezone.now() + timedelta(minutes=6)
        with patch("accounts.services.hercontrole.timezone.now", return_value=later):
            self.assertFalse(is_vers(request))  # type: ignore[arg-type]

    def test_foute_code_maakt_niets_vers(self) -> None:
        request = self._request()
        self.assertFalse(bevestig(request, "000000"))  # type: ignore[arg-type]
        self.assertFalse(is_vers(request))  # type: ignore[arg-type]

    def test_zonder_bevestigd_device_lukt_het_nooit(self) -> None:
        self.device.confirmed = False
        self.device.save()
        request = self._request()
        self.assertFalse(bevestig(request, _code(self.device)))  # type: ignore[arg-type]

    def test_hercontrole_van_een_andere_gebruiker_telt_niet(self) -> None:
        request = self._request()
        request.session[SESSIE_SLEUTEL] = {"user": 999999, "op": timezone.now().timestamp()}  # type: ignore[attr-defined]
        self.assertFalse(is_vers(request))  # type: ignore[arg-type]

    def test_vergeet_gebruikt_de_hercontrole_op(self) -> None:
        request = self._request()
        bevestig(request, _code(self.device))  # type: ignore[arg-type]
        vergeet(request)  # type: ignore[arg-type]
        self.assertFalse(is_vers(request))  # type: ignore[arg-type]


class HercontroleViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)

    def test_juiste_code_geeft_200(self) -> None:
        url = reverse("hercontrole-2fa")
        self.assertEqual(self.client.post(url, {"code": _code(self.device)}).status_code, 200)

    def test_foute_code_geeft_400(self) -> None:
        url = reverse("hercontrole-2fa")
        self.assertEqual(self.client.post(url, {"code": "000000"}).status_code, 400)
        self.assertEqual(self.client.post(url, {"code": "abc"}).status_code, 400)

    def test_get_mag_niet(self) -> None:
        self.assertEqual(self.client.get(reverse("hercontrole-2fa")).status_code, 405)

    def test_niet_ingelogd_wordt_doorgestuurd(self) -> None:
        self.client.logout()
        self.assertEqual(
            self.client.post(reverse("hercontrole-2fa"), {"code": "1"}).status_code, 302
        )

    def test_decorator_weigert_zonder_verse_hercontrole(self) -> None:
        beschermd = vereist_verse_2fa(lambda request: HttpResponse("ok"))
        request = RequestFactory().post("/")
        request.user = User.objects.get(pk=self.user.pk)
        request.session = self.client.session
        self.assertEqual(beschermd(request).status_code, 403)
        bevestig(request, _code(self.device))
        self.assertEqual(beschermd(request).status_code, 200)
