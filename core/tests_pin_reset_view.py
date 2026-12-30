"""Integratietest: eigenaar reset een medewerker-pincode via de medewerkers-tab.

PLAN_KASSA_PINCODE_LOGIN COMMIT_8b. De settings-router gate't op ROLE_OWNER;
een cashier kan de reset niet uitvoeren.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import override_settings

from core.models import ActivityLog, TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.services.pin_auth import set_pin


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class PinResetViewTests(MadeFlowTestCase):
    URL = "/settings/medewerkers/"

    def setUp(self) -> None:
        super().setUp()
        self.cashier_user = User.objects.create_user(
            username="cashier_pinreset", password="pw"  # noqa: S106
        )
        self.cashier = TenantStaff.objects.create(
            user=self.cashier_user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        set_pin(self.cashier, "123456")

    def test_eigenaar_reset_pincode_met_log(self) -> None:
        resp = self.client.post(self.URL, {"action": "reset_pin", "staff_id": self.cashier.pk})
        self.assertEqual(resp.status_code, 302)
        self.cashier.refresh_from_db()
        self.assertEqual(self.cashier.pin_hash, "")
        self.assertEqual(self.cashier.login_type, "password")
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="kassa_pin_reset").exists()
        )

    def test_cashier_kan_niet_resetten(self) -> None:
        other_user = User.objects.create_user(username="cashier_other", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=other_user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.client.logout()
        self.client.login(username="cashier_other", password="pw")
        resp = self.client.post(self.URL, {"action": "reset_pin", "staff_id": self.cashier.pk})
        self.assertIn(resp.status_code, (403, 302))
        self.cashier.refresh_from_db()
        self.assertNotEqual(self.cashier.pin_hash, "")
