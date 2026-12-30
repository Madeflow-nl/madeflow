"""Integratie-tests voor de Beveiliging-tab (view + router + service-koppeling).

Borgt: owner ziet de tab, lagere rol wordt geweigerd (router owner-only), een POST
zet de policy via de C3-service en logt, en de master kan niet zonder bevestiging
uit (fail-closed buitendeur). Conform CLAUDE.md (view = HTTP/binding, geen logica).
"""

from __future__ import annotations

from core.models import ActivityLog, TenantStaff, TenantStaffTotpPolicy
from core.test_base import MadeFlowTestCase

URL = "/settings/beveiliging/"


class BeveiligingTabAccessTests(MadeFlowTestCase):
    def test_owner_loads_tab(self) -> None:
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tweestapsverificatie voor mijn team")

    def test_lower_role_denied(self) -> None:
        self.staff.role = TenantStaff.ROLE_BAKER
        self.staff.save(update_fields=["role"])
        self.client.force_login(self.user)
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 403)

    def test_sidebar_link_visible_for_owner(self) -> None:
        response = self.client.get("/settings/bedrijf/")
        self.assertContains(response, 'href="/settings/beveiliging/"')


class BeveiligingTabPostTests(MadeFlowTestCase):
    def test_post_sets_policy_and_logs(self) -> None:
        response = self.client.post(
            URL,
            {"totp_active": "on", "employee_required": "on"},  # baker_required uit
        )
        self.assertEqual(response.status_code, 302)

        baker = TenantStaffTotpPolicy.objects.for_tenant(self.tenant).get(
            role=TenantStaff.ROLE_BAKER
        )
        employee = TenantStaffTotpPolicy.objects.for_tenant(self.tenant).get(
            role=TenantStaff.ROLE_EMPLOYEE
        )
        self.assertFalse(baker.required)
        self.assertTrue(employee.required)
        self.assertTrue(
            ActivityLog.objects.for_tenant(self.tenant).filter(action="totp_policy_set").exists()
        )

    def test_master_off_without_confirm_not_executed(self) -> None:
        # totp_active afwezig (uit) + geen confirm -> Form invalid -> service draait niet.
        self.client.post(URL, {"employee_required": "on"})
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.totp_active)
        self.assertFalse(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="totp_master_disabled")
            .exists()
        )

    def test_master_off_with_confirm_disables_and_logs(self) -> None:
        self.client.post(URL, {"confirm_master_off": "on"})
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.totp_active)
        self.assertTrue(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="totp_master_disabled")
            .exists()
        )
