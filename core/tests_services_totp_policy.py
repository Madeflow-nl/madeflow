"""Tests voor core/services/totp_policy_service.py (2FA master + per-rol-policy).

Borgt het fail-closed gedrag: de hoofdschakelaar uitzetten kan niet zonder
``confirm=True`` (en levert een expliciete risk-acceptance-audit), een onbekende of
niet-instelbare rol wordt geweigerd, en mutaties blijven tenant-gescoopt. Conform
CLAUDE.md (service-laag test in dezelfde commit + log_activity-dekking).
"""

from __future__ import annotations

from django.core.exceptions import ValidationError

from core.models import ActivityLog, TenantStaff, TenantStaffTotpPolicy
from core.services.totp_policy_service import set_role_policy, set_totp_master
from core.test_base import TwoTenantTestCase


class SetTotpMasterTests(TwoTenantTestCase):
    def test_disable_requires_confirm(self) -> None:
        # Tenant staat aan (seed/default); uitzetten zonder confirm = geweigerd.
        with self.assertRaises(ValidationError):
            set_totp_master(tenant=self.tenant, active=False, actor=self.user)
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.totp_active)

    def test_disable_with_confirm_logs_risk_acceptance(self) -> None:
        set_totp_master(tenant=self.tenant, active=False, actor=self.user, confirm=True)

        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.totp_active)
        entry = ActivityLog.objects.for_tenant(self.tenant).get(action="totp_master_disabled")
        self.assertEqual(entry.actor, self.user)
        self.assertIsNotNone(entry.created_at)  # "wanneer" vastgelegd
        self.assertEqual(entry.changes["totp_active"], {"old": True, "new": False})

    def test_enable_logs(self) -> None:
        set_totp_master(tenant=self.tenant, active=False, actor=self.user, confirm=True)
        set_totp_master(tenant=self.tenant, active=True, actor=self.user)

        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.totp_active)
        self.assertTrue(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="totp_master_enabled")
            .exists()
        )

    def test_no_change_no_audit(self) -> None:
        # Tenant staat al aan; nogmaals aanzetten = geen wijziging, geen audit-ruis.
        before = ActivityLog.objects.for_tenant(self.tenant).count()
        set_totp_master(tenant=self.tenant, active=True, actor=self.user)
        self.assertEqual(ActivityLog.objects.for_tenant(self.tenant).count(), before)


class SetRolePolicyTests(TwoTenantTestCase):
    def test_valid_baker_sets_and_logs(self) -> None:
        set_role_policy(
            tenant=self.tenant, role=TenantStaff.ROLE_BAKER, required=False, actor=self.user
        )

        policy = TenantStaffTotpPolicy.objects.for_tenant(self.tenant).get(
            role=TenantStaff.ROLE_BAKER
        )
        self.assertFalse(policy.required)
        self.assertTrue(
            ActivityLog.objects.for_tenant(self.tenant).filter(action="totp_policy_set").exists()
        )

    def test_invalid_role_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            set_role_policy(tenant=self.tenant, role="admin", required=True, actor=self.user)

    def test_owner_not_configurable(self) -> None:
        with self.assertRaises(ValidationError):
            set_role_policy(
                tenant=self.tenant, role=TenantStaff.ROLE_OWNER, required=True, actor=self.user
            )

    def test_cashier_not_configurable(self) -> None:
        with self.assertRaises(ValidationError):
            set_role_policy(
                tenant=self.tenant, role=TenantStaff.ROLE_CASHIER, required=True, actor=self.user
            )

    def test_tenant_scoping(self) -> None:
        """Een policy zetten in tenant A raakt tenant B niet."""
        set_role_policy(
            tenant=self.other_tenant,
            role=TenantStaff.ROLE_EMPLOYEE,
            required=False,
            actor=self.other_user,
        )
        # B heeft nu een employee-rij; A's employee-rij (seed, required=True) is onaangeroerd.
        self.assertFalse(
            TenantStaffTotpPolicy.objects.for_tenant(self.other_tenant)
            .get(role=TenantStaff.ROLE_EMPLOYEE)
            .required
        )
        self.assertFalse(
            TenantStaffTotpPolicy.objects.for_tenant(self.tenant)
            .filter(role=TenantStaff.ROLE_EMPLOYEE, required=False)
            .exists()
        )
