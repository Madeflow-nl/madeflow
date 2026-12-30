"""Tests voor het set_2fa management command."""

from __future__ import annotations

from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError

from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase


class Set2faCommandTests(MadeFlowTestCase):
    """De schakelaar per tenant en voor alle staging-tenants tegelijk."""

    def setUp(self) -> None:
        super().setUp()
        self.actor = User.objects.create_superuser("platformbeheer", "ops@madeflow.nl", "x")
        self.tenant.totp_active = True
        self.tenant.domain = ""
        self.tenant.save(update_fields=["totp_active", "domain"])

    def _call(self, *args: str) -> str:
        out = StringIO()
        call_command("set_2fa", *args, "--actor", "platformbeheer", stdout=out)
        return out.getvalue()

    def test_zet_2fa_uit_voor_een_tenant(self) -> None:
        self._call("--tenant", self.tenant.slug, "--off")
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.totp_active)

    def test_zet_2fa_weer_aan(self) -> None:
        self.tenant.totp_active = False
        self.tenant.save(update_fields=["totp_active"])
        self._call("--tenant", self.tenant.slug, "--on")
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.totp_active)

    def test_uitzetten_wordt_gelogd_met_actor(self) -> None:
        """Zonder audit-regel is 2FA-uit een stille wijziging."""
        self._call("--tenant", self.tenant.slug, "--off")
        entry = ActivityLog.objects.filter(
            tenant=self.tenant, action="totp_master_disabled"
        ).first()
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.actor, self.actor)

    def test_dry_run_wijzigt_niets(self) -> None:
        output = self._call("--tenant", self.tenant.slug, "--off", "--dry-run")
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.totp_active)
        self.assertIn("zou UIT worden", output)

    def test_all_staging_slaat_tenant_met_eigen_domein_over(self) -> None:
        """Een klant op zijn eigen domein is geen staging en houdt zijn 2FA."""
        eigen = Tenant.objects.create(
            name="Eigen Domein", slug="eigendomein", domain="eigendomein.nl", totp_active=True
        )
        self._call("--all-staging", "--off")

        self.tenant.refresh_from_db()
        eigen.refresh_from_db()
        self.assertFalse(self.tenant.totp_active, "staging-tenant moest uit")
        self.assertTrue(eigen.totp_active, "tenant met eigen domein moest ongemoeid blijven")

    def test_all_staging_slaat_inactieve_tenant_over(self) -> None:
        inactief = Tenant.objects.create(
            name="Gestopt", slug="gestopt", domain="", is_active=False, totp_active=True
        )
        self._call("--all-staging", "--off")
        inactief.refresh_from_db()
        self.assertTrue(inactief.totp_active)

    def test_onbekende_tenant_stopt(self) -> None:
        with self.assertRaises(CommandError):
            self._call("--tenant", "bestaatniet", "--off")

    def test_onbekende_actor_stopt(self) -> None:
        """Fail-closed: geen audit-spoor kunnen schrijven = niet wijzigen."""
        out = StringIO()
        with self.assertRaises(CommandError):
            call_command(
                "set_2fa", "--tenant", self.tenant.slug, "--off", "--actor", "spook", stdout=out
            )
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.totp_active)

    def test_ongewijzigde_stand_geeft_geen_auditruis(self) -> None:
        self._call("--tenant", self.tenant.slug, "--on")
        self.assertFalse(
            ActivityLog.objects.filter(
                tenant=self.tenant, action__startswith="totp_master"
            ).exists()
        )
