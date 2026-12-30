"""Tests voor de 2FA-opslaglaag: ``TenantStaffTotpPolicy`` + seed-migratie.

Dekt het model (default, unique-constraint, tenant-scoping) en de
``0061_seed_totp_policies`` data-migratie (non-demo aan, demo overgeslagen,
idempotent). De migratie-forward wordt direct aangeroepen tegen de live
model-registry (geen migration-executor-lib in de repo), net als
``accounts/tests_backfill_auto_send_invoice.py``.
"""

from __future__ import annotations

from importlib import import_module

from django.apps import apps as global_apps
from django.db import IntegrityError, transaction

from core.models import Tenant, TenantStaff, TenantStaffTotpPolicy
from core.test_base import TwoTenantTestCase

_migration = import_module("core.migrations.0061_seed_totp_policies")
seed_totp_policies = _migration.seed_totp_policies


class TenantStaffTotpPolicyModelTests(TwoTenantTestCase):
    def test_required_defaults_to_true(self) -> None:
        policy = TenantStaffTotpPolicy.objects.create(
            tenant=self.other_tenant,
            role=TenantStaff.ROLE_BAKER,
        )
        policy.refresh_from_db()
        self.assertTrue(policy.required)

    def test_unique_per_tenant_role(self) -> None:
        TenantStaffTotpPolicy.objects.create(
            tenant=self.other_tenant,
            role=TenantStaff.ROLE_EMPLOYEE,
            required=True,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            TenantStaffTotpPolicy.objects.create(
                tenant=self.other_tenant,
                role=TenantStaff.ROLE_EMPLOYEE,
                required=False,
            )

    def test_same_role_allowed_across_tenants(self) -> None:
        """Dezelfde rol mag in twee tenants bestaan (de constraint is per-tenant).

        Rol ``cashier`` wordt nooit door de seed aangeraakt, dus de assertie hangt
        niet af van de pk=1-tenant die bij de test-DB-bouw al geseed is.
        """
        a = TenantStaffTotpPolicy.objects.create(tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        b = TenantStaffTotpPolicy.objects.create(
            tenant=self.other_tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.assertNotEqual(a.pk, b.pk)

    def test_for_tenant_scoping_isolates(self) -> None:
        """Een policy van tenant B is onzichtbaar binnen tenant A's scope.

        Rol ``cashier`` wordt niet geseed, dus tenant A heeft 'm zeker niet en de
        isolatie-assertie is niet vervuild door seed-rijen.
        """
        TenantStaffTotpPolicy.objects.create(
            tenant=self.other_tenant, role=TenantStaff.ROLE_CASHIER
        )
        own = TenantStaffTotpPolicy.objects.for_tenant(self.tenant)
        other = TenantStaffTotpPolicy.objects.for_tenant(self.other_tenant)
        self.assertEqual(other.filter(role=TenantStaff.ROLE_CASHIER).count(), 1)
        self.assertFalse(own.filter(role=TenantStaff.ROLE_CASHIER).exists())


class SeedTotpPoliciesMigrationTests(TwoTenantTestCase):
    """``other_tenant`` wordt in setUp ná de migraties aangemaakt, dus heeft nog
    geen policy-rijen; ``self.tenant`` (pk=1) is al door 0061 geseed."""

    def _run(self) -> int:
        return int(seed_totp_policies(global_apps, None))

    def test_seeds_non_demo_tenant(self) -> None:
        self.other_tenant.totp_active = False
        self.other_tenant.save(update_fields=["totp_active"])

        self._run()

        self.other_tenant.refresh_from_db()
        self.assertTrue(self.other_tenant.totp_active)
        roles = set(
            TenantStaffTotpPolicy.objects.for_tenant(self.other_tenant)
            .filter(required=True)
            .values_list("role", flat=True)
        )
        self.assertEqual(roles, {TenantStaff.ROLE_BAKER, TenantStaff.ROLE_EMPLOYEE})

    def test_skips_demo_tenant(self) -> None:
        demo = Tenant.objects.create(
            name="Demo Bakkerij",
            slug="demo-seed",
            is_demo=True,
            totp_active=False,
        )

        self._run()

        demo.refresh_from_db()
        self.assertFalse(demo.totp_active)
        self.assertFalse(TenantStaffTotpPolicy.objects.for_tenant(demo).exists())

    def test_idempotent(self) -> None:
        first = self._run()
        second = self._run()

        # other_tenant had geen rijen -> eerste run seedt 'm, tweede niet meer.
        self.assertGreaterEqual(first, 1)
        self.assertEqual(second, 0)
        self.assertEqual(TenantStaffTotpPolicy.objects.for_tenant(self.other_tenant).count(), 2)
