"""Demo-inhoud behoudt expliciet ingestelde routering en ontvangers."""

from __future__ import annotations

from io import StringIO

from core.management.commands.seed_demo_data import Command
from core.models import Tenant
from core.test_base import TwoTenantTestCase


class SeedDemoDefaultsTests(TwoTenantTestCase):
    def test_repeated_seeding_preserves_both_tenant_routes_and_recipients(self) -> None:
        self.tenant.notification_email = "beheer@example.com"
        self.tenant.save(update_fields=["notification_email"])
        self.other_tenant.notification_email = ""
        self.other_tenant.save(update_fields=["notification_email"])
        before = {
            tenant.pk: (tenant.slug, tenant.notification_email, tenant.domain)
            for tenant in (self.tenant, self.other_tenant)
        }
        command = Command(stdout=StringIO())
        command._verbosity = 0
        for _ in range(2):
            for tenant in (self.tenant, self.other_tenant):
                command._seed_tenant_details(tenant)
                for pk, expected in before.items():
                    saved = Tenant.objects.get(pk=pk)
                    self.assertEqual((saved.slug, saved.notification_email, saved.domain), expected)
                tenant.refresh_from_db()
                self.assertTrue(tenant.is_demo)
                self.assertEqual(tenant.company_city, "Utrecht")
