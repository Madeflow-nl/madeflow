"""maak_demo_tenant: kale, door seed_fictieve_demo geaccepteerde demo-tenant (`make demo`)."""

from __future__ import annotations

from io import StringIO

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.test import TestCase

from core.models import Tenant, TenantStaff
from core.services._fictieve_demo_preflight import _check_fresh_tenant, _check_tenant


def _run(*args: str) -> list[str]:
    out = StringIO()
    call_command("maak_demo_tenant", *args, stdout=out)
    return out.getvalue().strip().splitlines()


class MaakDemoTenantTests(TestCase):
    def test_maakt_verse_demo_tenant_met_eigenaar(self) -> None:
        regels = _run()
        tenant = Tenant.objects.get(pk=int(regels[-1]))
        self.assertTrue(tenant.is_demo)
        self.assertEqual(tenant.slug, "voorbeeldbakkerij")
        staff = TenantStaff.objects.get(tenant=tenant)
        self.assertEqual(staff.role, TenantStaff.ROLE_OWNER)
        self.assertEqual(staff.user.username, "demo@example.com")
        wachtwoord = regels[1].removeprefix("Wachtwoord: ")
        self.assertTrue(staff.user.check_password(wachtwoord))
        # De fictieve demo accepteert deze tenant als vers.
        _check_tenant(tenant)
        _check_fresh_tenant(tenant)

    def test_tweede_keer_verandert_niets(self) -> None:
        eerste = _run()
        tweede = _run()
        self.assertEqual(eerste[-1], tweede[-1])
        self.assertEqual(tweede[1], "Wachtwoord: ongewijzigd")
        self.assertEqual(Tenant.objects.filter(slug="voorbeeldbakkerij").count(), 1)
        self.assertEqual(User.objects.filter(username="demo@example.com").count(), 1)

    def test_weigert_een_bestaande_echte_tenant(self) -> None:
        echt = Tenant.objects.create(name="Voorbeeldbakkerij", slug="voorbeeldbakkerij")
        with self.assertRaises(CommandError):
            _run()
        echt.refresh_from_db()
        self.assertFalse(echt.is_demo)
        self.assertFalse(TenantStaff.objects.filter(tenant=echt).exists())
