"""Tests voor de sliding expiry van de kassa-device-cookie.

Een vertrouwd toestel verliep precies 90 dagen na "onthoud mij", ook als het elke
dag aan de balie stond. Het viel dan terug op onbekend: geen pincode-unlock en
geen gekoppelde pinterminal, waarna het afhaalscherm pin handmatig wegboekte
(KRS-2026-1687, 17 sep 2026). Elk bezoek aan de kassa verlengt de cookie nu.

Fail-closed blijft staan: een onbekend of ingetrokken token krijgt niets terug.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import (
    DEVICE_TOKEN_COOKIE,
    REMEMBER_ME_SECONDS,
    hash_device_token,
)


@override_settings(ALLOWED_HOSTS=["*"])
class DeviceCookieRefreshTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.raw_token = "device-token-abc"  # noqa: S105
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.cashier,
            device_token_hash=hash_device_token(self.raw_token),
            label="Balie-tablet",
        )
        self.client = Client()
        self.client.login(username="kassa1", password="pw")

    def _open_kassa(self) -> Any:
        return self.client.get("/", HTTP_HOST=self.kassa_host)

    def test_bezoek_verlengt_de_device_cookie(self) -> None:
        """Het toestel blijft vertrouwd zolang het gebruikt wordt."""
        self.client.cookies[DEVICE_TOKEN_COOKIE] = self.raw_token
        resp = self._open_kassa()

        self.assertEqual(resp.status_code, 200)
        cookie = resp.cookies.get(DEVICE_TOKEN_COOKIE)
        self.assertIsNotNone(cookie, "kassa-bezoek zet de device-cookie niet opnieuw")
        assert cookie is not None
        self.assertEqual(cookie.value, self.raw_token)
        self.assertEqual(int(cookie["max-age"]), REMEMBER_ME_SECONDS)
        # Dezelfde vlaggen als bij het enrollen, anders vervangt de browser hem niet.
        self.assertTrue(cookie["secure"])
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")

    def test_onbekend_token_krijgt_geen_cookie(self) -> None:
        """Fail-closed: een token dat nergens bij hoort wordt niet verlengd."""
        self.client.cookies[DEVICE_TOKEN_COOKIE] = "niet-van-ons"
        resp = self._open_kassa()

        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(DEVICE_TOKEN_COOKIE, resp.cookies)

    def test_ingetrokken_toestel_krijgt_geen_cookie(self) -> None:
        """De noodknop blijft werken: intrekken is definitief, ook bij gebruik."""
        self.device.revoked_at = timezone.now()
        self.device.save(update_fields=["revoked_at"])
        self.client.cookies[DEVICE_TOKEN_COOKIE] = self.raw_token
        resp = self._open_kassa()

        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(DEVICE_TOKEN_COOKIE, resp.cookies)

    def test_zonder_cookie_gebeurt_er_niets(self) -> None:
        """Een toestel dat nooit vertrouwd is blijft onbekend."""
        resp = self._open_kassa()

        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(DEVICE_TOKEN_COOKIE, resp.cookies)
