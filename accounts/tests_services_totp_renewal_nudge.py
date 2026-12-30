"""Tests voor de 2FA renewal-nudge: ``iat`` in trust-token + banner-context.

Deterministisch via ``FrozenTimeMixin`` (ADR-0009, geen live klok): de tokens
krijgen een gecontroleerde ``iat`` en de banner-toestanden (7/2 dagen, uren op de
laatste dag) worden tegen de bevroren klok geijkt. Borgt ook dat oude iat-loze
tokens vertrouwd blijven en dat de banner niet op de kassa-host of 2FA-pagina's
verschijnt.
"""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.http import HttpRequest
from django.test import RequestFactory
from django.utils import timezone

from accounts.services.totp_trust import (
    _SALT,
    device_is_trusted,
    make_trust_token,
    trust_seconds_remaining,
)
from core.context_processors import totp_renewal_nudge
from core.test_base import FrozenTimeMixin, MadeFlowTestCase

DAY = 60 * 60 * 24


class RenewalNudgeTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        from django_otp.plugins.otp_totp.models import TOTPDevice

        self.device = TOTPDevice.objects.create(user=self.user, name="2fa", confirmed=True)

    def _token(self, *, days_ago: float = 0, hours_ago: float = 0, with_iat: bool = True) -> str:
        payload = signing.loads(make_trust_token(self.user, self.tenant.pk), salt=_SALT)
        payload.pop("iat", None)
        if with_iat:
            issued = timezone.now() - timedelta(days=days_ago, hours=hours_ago)
            payload["iat"] = int(issued.timestamp())
        return signing.dumps(payload, salt=_SALT)

    def _request(
        self, token: str | None = None, *, path: str = "/orders/", urlconf: str = ""
    ) -> HttpRequest:
        request = RequestFactory().get(path)
        request.user = self.user
        request.tenant = self.tenant  # type: ignore[attr-defined]
        if urlconf:
            request.urlconf = urlconf  # type: ignore[attr-defined]
        if token is not None:
            request.COOKIES[settings.TOTP_TRUST_COOKIE] = token
        return request

    # ---- iat in token + terugwaartse compatibiliteit ----

    def test_make_trust_token_bevat_iat(self) -> None:
        data = signing.loads(make_trust_token(self.user, self.tenant.pk), salt=_SALT)
        self.assertIn("iat", data)
        self.assertAlmostEqual(data["iat"], int(timezone.now().timestamp()), delta=5)

    def test_actueel_token_zonder_iat_blijft_vertrouwd(self) -> None:
        request = self._request(self._token(with_iat=False))
        self.assertTrue(device_is_trusted(request, self.user))

    # ---- trust_seconds_remaining ----

    def test_seconds_remaining_exact(self) -> None:
        request = self._request(self._token(days_ago=25))
        self.assertEqual(trust_seconds_remaining(request, self.user), 5 * DAY)

    def test_seconds_remaining_none_zonder_iat(self) -> None:
        request = self._request(self._token(with_iat=False))
        self.assertIsNone(trust_seconds_remaining(request, self.user))

    def test_seconds_remaining_none_zonder_cookie(self) -> None:
        self.assertIsNone(trust_seconds_remaining(self._request(), self.user))

    # ---- banner-toestanden ----

    def test_banner_calm_op_zeven_dagen(self) -> None:
        nudge = totp_renewal_nudge(self._request(self._token(days_ago=23)))["totp_nudge"]
        self.assertEqual(nudge["tone"], "calm")
        self.assertIn("7 dagen", nudge["text"])

    def test_banner_warm_op_twee_dagen(self) -> None:
        nudge = totp_renewal_nudge(self._request(self._token(days_ago=28)))["totp_nudge"]
        self.assertEqual(nudge["tone"], "warm")
        self.assertIn("2 dagen", nudge["title"])

    def test_banner_uren_op_laatste_dag(self) -> None:
        nudge = totp_renewal_nudge(self._request(self._token(days_ago=29, hours_ago=18)))[
            "totp_nudge"
        ]
        self.assertEqual(nudge["tone"], "warm")
        self.assertIn("6 uur", nudge["title"])

    def test_banner_today_in_laatste_uur(self) -> None:
        nudge = totp_renewal_nudge(self._request(self._token(days_ago=29, hours_ago=23)))[
            "totp_nudge"
        ]
        self.assertEqual(nudge["tone"], "today")
        self.assertIn("1 uur", nudge["title"])

    # ---- verborgen-gevallen ----

    def test_geen_banner_buiten_venster(self) -> None:
        # 10 dagen geleden uitgegeven -> nog 20 dagen, ruim buiten de 7-dagen-window.
        self.assertEqual(totp_renewal_nudge(self._request(self._token(days_ago=10))), {})

    def test_geen_banner_op_kassa_host(self) -> None:
        request = self._request(self._token(days_ago=28), urlconf="kassa.urls")
        self.assertEqual(totp_renewal_nudge(request), {})

    def test_geen_banner_op_2fa_pagina(self) -> None:
        request = self._request(self._token(days_ago=28), path="/account/2fa/verifieren/")
        self.assertEqual(totp_renewal_nudge(request), {})

    def test_geen_banner_als_master_uit(self) -> None:
        # Eigenaar zette 2FA voor de tenant uit -> een nog-geldige trust-cookie mag
        # de "vernieuw"-banner niet meer tonen (nudge respecteert de tenant-state).
        request = self._request(self._token(days_ago=28))
        request.tenant.totp_active = False  # type: ignore[attr-defined]
        self.assertEqual(totp_renewal_nudge(request), {})

    def test_geen_banner_zonder_iat(self) -> None:
        # Vertrouwd, maar geen iat -> timing onbekend -> geen banner (bewuste keuze).
        request = self._request(self._token(with_iat=False))
        self.assertEqual(totp_renewal_nudge(request), {})

    def test_geen_banner_zonder_vertrouwd_apparaat(self) -> None:
        self.assertEqual(totp_renewal_nudge(self._request()), {})

    def test_vernieuwen_reset_de_teller(self) -> None:
        # Een vers token (nu uitgegeven) -> remaining ~30d -> geen banner meer.
        request = self._request(make_trust_token(self.user, self.tenant.pk))
        self.assertEqual(totp_renewal_nudge(request), {})
