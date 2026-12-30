"""Integratietest: eigenaar reset de 2FA van een medewerker via de medewerkers-tab.

De settings-router gate't op ROLE_OWNER; een cashier kan de reset niet uitvoeren.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import override_settings
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import TotpRecoveryCode
from core.models import ActivityLog, Tenant, TenantStaff
from core.test_base import MadeFlowTestCase


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class TotpResetViewTests(MadeFlowTestCase):
    URL = "/settings/medewerkers/"

    def setUp(self) -> None:
        super().setUp()
        self.baker_user = User.objects.create_user(
            username="baker_2fa", password="pw"
        )  # noqa: S106
        self.baker = TenantStaff.objects.create(
            user=self.baker_user, tenant=self.tenant, role=TenantStaff.ROLE_BAKER
        )
        TOTPDevice.objects.create(user=self.baker_user, name="default", confirmed=True)

    def test_eigenaar_reset_2fa_met_log(self) -> None:
        resp = self.client.post(self.URL, {"action": "reset_2fa", "staff_id": self.baker.pk})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(TOTPDevice.objects.filter(user=self.baker_user).count(), 0)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="totp_reset_door_eigenaar"
            ).exists()
        )

    def test_baker_kan_niet_resetten(self) -> None:
        self.client.logout()
        self.client.login(username="baker_2fa", password="pw")
        resp = self.client.post(self.URL, {"action": "reset_2fa", "staff_id": self.baker.pk})
        self.assertIn(resp.status_code, (403, 302))
        self.assertEqual(TOTPDevice.objects.filter(user=self.baker_user).count(), 1)

    def test_gedeelde_user_wordt_niet_gereset(self) -> None:
        other_tenant = Tenant.objects.create(
            name="Andere resetbakkerij",
            slug="andere-resetbakkerij",
            domain="andere-resetbakkerij.example",
        )
        TenantStaff.objects.create(
            user=self.baker_user,
            tenant=other_tenant,
            role=TenantStaff.ROLE_BAKER,
        )
        recovery = TotpRecoveryCode.objects.create(user=self.baker_user, code_hash="x")

        response = self.client.post(
            self.URL,
            {"action": "reset_2fa", "staff_id": self.baker.pk},
            follow=True,
        )

        self.assertContains(response, "ook bij een andere bakkerij")
        self.assertEqual(TOTPDevice.objects.filter(user=self.baker_user).count(), 1)
        self.assertTrue(TotpRecoveryCode.objects.filter(pk=recovery.pk).exists())
        self.assertFalse(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="totp_reset_door_eigenaar",
            ).exists()
        )

    def test_platformbeheerder_wordt_niet_gereset(self) -> None:
        platform_user = User.objects.create_superuser(
            username="platform-reset-target",
            password="pw",  # noqa: S106
            email="platform-reset@example.com",
        )
        platform_staff = TenantStaff.objects.create(
            user=platform_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_BAKER,
        )
        device = TOTPDevice.objects.create(user=platform_user, name="default", confirmed=True)
        recovery = TotpRecoveryCode.objects.create(user=platform_user, code_hash="platform")

        response = self.client.post(
            self.URL,
            {"action": "reset_2fa", "staff_id": platform_staff.pk},
            follow=True,
        )

        self.assertContains(response, "platformbeheerder")
        self.assertTrue(TOTPDevice.objects.filter(pk=device.pk).exists())
        self.assertTrue(TotpRecoveryCode.objects.filter(pk=recovery.pk).exists())
        self.assertFalse(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="totp_reset_door_eigenaar",
                target_id=platform_user.pk,
            ).exists()
        )
