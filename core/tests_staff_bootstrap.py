"""Tests voor staff bootstrap: signal, management command, seed_demo_data."""

from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase

# ---------------------------------------------------------------------------
# Signal tests
# ---------------------------------------------------------------------------


class TenantCreationSignalTest(MadeFlowTestCase):
    """Tests voor het post_save signal op Tenant."""

    def test_tenant_with_created_by_creates_owner(self) -> None:
        """Tenant aanmaken met _created_by maakt TenantStaff record."""
        tenant = Tenant(name="Nieuwe Bakkerij", slug="nieuwe")
        tenant._created_by = self.user  # type: ignore[attr-defined]
        tenant.save()

        staff = TenantStaff.objects.filter(user=self.user, tenant=tenant).first()
        self.assertIsNotNone(staff)
        self.assertEqual(staff.role, TenantStaff.ROLE_OWNER)  # type: ignore[union-attr]

    def test_tenant_without_created_by_no_staff(self) -> None:
        """Tenant aanmaken zonder _created_by maakt geen TenantStaff."""
        tenant = Tenant.objects.create(name="Zonder Owner", slug="zonder")

        staff_count = TenantStaff.objects.filter(tenant=tenant).count()
        self.assertEqual(staff_count, 0)

    def test_tenant_update_no_new_staff(self) -> None:
        """Tenant updaten maakt geen nieuw TenantStaff record."""
        initial_count = TenantStaff.objects.count()

        self.tenant.name = "Aangepaste Naam"
        self.tenant._created_by = self.user  # type: ignore[attr-defined]
        self.tenant.save()

        self.assertEqual(TenantStaff.objects.count(), initial_count)

    def test_signal_no_duplicate(self) -> None:
        """Dubbel aanroepen maakt geen duplicaat."""
        tenant = Tenant(name="Dubbel Test", slug="dubbel")
        tenant._created_by = self.user  # type: ignore[attr-defined]
        tenant.save()

        # Handmatig nog een keer proberen (simulatie)
        TenantStaff.objects.get_or_create(
            user=self.user,
            tenant=tenant,
            defaults={"role": TenantStaff.ROLE_OWNER},
        )

        count = TenantStaff.objects.filter(user=self.user, tenant=tenant).count()
        self.assertEqual(count, 1)


# ---------------------------------------------------------------------------
# Bootstrap command tests
# ---------------------------------------------------------------------------


class BootstrapCommandTest(MadeFlowTestCase):
    """Tests voor create_tenant_staff --bootstrap."""

    def test_bootstrap_creates_owner_for_tenants_without(self) -> None:
        """Bootstrap maakt owner records voor tenants zonder owner."""
        # Maak een tenant zonder owner
        orphan = Tenant.objects.create(name="Orphan Bakkerij", slug="orphan")

        out = StringIO()
        call_command(
            "create_tenant_staff",
            "--bootstrap",
            "--default-owner",
            self.user.username,
            stdout=out,
        )

        self.assertTrue(
            TenantStaff.objects.filter(
                user=self.user, tenant=orphan, role=TenantStaff.ROLE_OWNER
            ).exists()
        )
        self.assertIn("Bootstrap complete", out.getvalue())

    def test_bootstrap_skips_tenants_with_owner(self) -> None:
        """Bootstrap skipt tenants die al een owner hebben."""
        out = StringIO()
        call_command(
            "create_tenant_staff",
            "--bootstrap",
            "--default-owner",
            self.user.username,
            stdout=out,
        )

        # self.tenant already has self.staff as owner (from MadeFlowTestCase)
        # Should report 0 created
        self.assertIn("0 owner records created", out.getvalue())

    def test_bootstrap_without_default_owner_raises_error(self) -> None:
        """Bootstrap zonder --default-owner geeft CommandError."""
        with self.assertRaises(CommandError):
            call_command("create_tenant_staff", "--bootstrap")

    def test_bootstrap_with_nonexistent_user_raises_error(self) -> None:
        """Bootstrap met onbekende username geeft CommandError."""
        with self.assertRaises(CommandError):
            call_command(
                "create_tenant_staff",
                "--bootstrap",
                "--default-owner",
                "nonexistent_user",
            )
