"""Tests voor auto-vergrendelen (COMMIT_7): instel-doorgifte + sessie-behoud.

De client-side timer + MutationObserver zelf zijn licht (geen unit-test); hier
het server-deel: de twee KassaSettings-waarden komen als body-data-attributen in
de shell, en "vergrendelen" behoudt de sessie (geen volledige uitlog).
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.models import KassaSettings
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, enroll_device


@override_settings(ALLOWED_HOSTS=["*"])
class AutoLockSettingsHandoffTests(MadeFlowTestCase):
    """De shell krijgt auto_lock_after_minutes + lock_after_each_sale mee."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier_user = User.objects.create_user(
            username="cashier", password="cashierpass"  # noqa: S106
        )
        TenantStaff.objects.create(
            user=self.cashier_user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.client = Client()
        self.client.login(username="cashier", password="cashierpass")

    def _set_settings(self, minutes: int | None, lock_after_sale: bool) -> None:
        KassaSettings.objects.update_or_create(
            tenant=self.tenant,
            defaults={
                "auto_lock_after_minutes": minutes,
                "lock_after_each_sale": lock_after_sale,
            },
        )

    def test_settings_aan_komen_als_body_attrs(self) -> None:
        self._set_settings(10, True)
        html = self.client.get("/", HTTP_HOST=self.kassa_host).content.decode()
        self.assertIn('data-autolock-minutes="10"', html)
        self.assertIn('data-lock-after-sale="1"', html)
        self.assertIn("js/kassa/autolock.js", html)

    def test_auto_lock_uit_geeft_nul(self) -> None:
        self._set_settings(None, False)
        html = self.client.get("/", HTTP_HOST=self.kassa_host).content.decode()
        self.assertIn('data-autolock-minutes="0"', html)
        self.assertIn('data-lock-after-sale="0"', html)


@override_settings(ALLOWED_HOSTS=["*"])
class LockKeepsSessionTests(MadeFlowTestCase):
    """Auto-lock stuurt naar het pin-scherm zonder de sessie te beëindigen."""

    TOKEN = "tok_autolock_tablet"

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier_user = User.objects.create_user(
            username="cashier", password="cashierpass"  # noqa: S106
        )
        TenantStaff.objects.create(
            user=self.cashier_user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        enroll_device(self.tenant, self.cashier_user, self.TOKEN, label="Balie-tablet")
        self.client = Client()
        self.client.cookies[DEVICE_TOKEN_COOKIE] = self.TOKEN
        self.client.login(username="cashier", password="cashierpass")

    def test_pin_scherm_na_lock_behoudt_sessie(self) -> None:
        """Het pin-scherm openen logt niet uit: de sessie blijft authenticated."""
        resp = self.client.get("/pin/unlock/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Voer je pincode in", resp.content.decode())
        self.assertEqual(self.client.session.get("_auth_user_id"), str(self.cashier_user.pk))
