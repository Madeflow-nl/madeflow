"""De schakelaars voor ovenscherm en print-agent: uit betekent dat de koppeling niet bestaat."""

from __future__ import annotations

from core.test_base import TwoTenantTestCase
from orders.models import PakbonPrintAgent
from orders.services.pakbon_print_agent import (
    get_active_pakbon_print_agent,
    issue_pakbon_print_credential,
)
from orders.services.pakbon_print_run import tenants_met_actieve_agent
from production.models import OvenScreenDevice
from production.services.oven_screen_device import (
    get_active_oven_screen_device,
    issue_oven_screen_credential,
)


class OvenschermSchakelaarTests(TwoTenantTestCase):
    def test_standaard_uit(self) -> None:
        self.assertFalse(self.tenant.oven_screen_enabled)
        self.assertFalse(self.other_tenant.oven_screen_enabled)

    def test_uit_weigert_aanmelden_zonder_device(self) -> None:
        with self.assertRaisesMessage(ValueError, "oven_screen_enabled"):
            issue_oven_screen_credential(tenant=self.tenant, label="Oven links")
        self.assertFalse(OvenScreenDevice.objects.for_tenant(self.tenant).exists())

    def test_uitzetten_sluit_een_geldig_credential_zonder_query(self) -> None:
        self.tenant.oven_screen_enabled = True
        self.tenant.save(update_fields=["oven_screen_enabled"])
        issued = issue_oven_screen_credential(tenant=self.tenant, label="Oven links")
        self.assertIsNotNone(
            get_active_oven_screen_device(tenant=self.tenant, raw_secret=issued.raw_secret)
        )

        self.tenant.oven_screen_enabled = False
        self.tenant.save(update_fields=["oven_screen_enabled"])

        with self.assertNumQueries(0):
            gevonden = get_active_oven_screen_device(
                tenant=self.tenant, raw_secret=issued.raw_secret
            )
        self.assertIsNone(gevonden)

    def test_schakelaar_van_de_ene_bakkerij_opent_de_andere_niet(self) -> None:
        self.tenant.oven_screen_enabled = True
        self.tenant.save(update_fields=["oven_screen_enabled"])

        with self.assertRaises(ValueError):
            issue_oven_screen_credential(tenant=self.other_tenant, label="Oven links")


class PrintAgentSchakelaarTests(TwoTenantTestCase):
    def test_standaard_uit(self) -> None:
        self.assertFalse(self.tenant.pakbon_print_enabled)
        self.assertFalse(self.other_tenant.pakbon_print_enabled)

    def test_uit_weigert_aanmelden_zonder_agent(self) -> None:
        with self.assertRaisesMessage(ValueError, "pakbon_print_enabled"):
            issue_pakbon_print_credential(tenant=self.tenant, label="Printer bakkerij")
        self.assertFalse(PakbonPrintAgent.objects.for_tenant(self.tenant).exists())

    def test_uitzetten_sluit_een_geldig_credential_zonder_query(self) -> None:
        self.tenant.pakbon_print_enabled = True
        self.tenant.save(update_fields=["pakbon_print_enabled"])
        issued = issue_pakbon_print_credential(tenant=self.tenant, label="Printer bakkerij")
        self.assertIsNotNone(
            get_active_pakbon_print_agent(tenant=self.tenant, raw_secret=issued.raw_secret)
        )

        self.tenant.pakbon_print_enabled = False
        self.tenant.save(update_fields=["pakbon_print_enabled"])

        with self.assertNumQueries(0):
            gevonden = get_active_pakbon_print_agent(
                tenant=self.tenant, raw_secret=issued.raw_secret
            )
        self.assertIsNone(gevonden)

    def test_ovenscherm_schakelaar_opent_de_print_agent_niet(self) -> None:
        self.tenant.oven_screen_enabled = True
        self.tenant.save(update_fields=["oven_screen_enabled"])

        with self.assertRaises(ValueError):
            issue_pakbon_print_credential(tenant=self.tenant, label="Printer bakkerij")

    def test_uitzetten_haalt_de_bakkerij_uit_de_printbewaking(self) -> None:
        self.tenant.pakbon_print_enabled = True
        self.tenant.save(update_fields=["pakbon_print_enabled"])
        issue_pakbon_print_credential(tenant=self.tenant, label="Printer bakkerij")
        self.assertEqual(list(tenants_met_actieve_agent()), [self.tenant])

        self.tenant.pakbon_print_enabled = False
        self.tenant.save(update_fields=["pakbon_print_enabled"])

        self.assertEqual(list(tenants_met_actieve_agent()), [])


class MigratieZetAanBijActiefApparaatTests(TwoTenantTestCase):
    """De migratie mag een werkend ovenscherm of een werkende printer niet stilzetten."""

    def _draai(self) -> None:
        from importlib import import_module

        from django.apps import apps

        migratie = import_module("core.migrations.0107_lokale_apparaten_schakelaars")
        migratie.zet_aan_bij_actief_apparaat(apps, None)
        self.tenant.refresh_from_db()
        self.other_tenant.refresh_from_db()

    def test_alleen_bakkerij_met_actief_apparaat_gaat_aan(self) -> None:
        OvenScreenDevice.objects.create(tenant=self.tenant, label="Oven", token_hash="a" * 64)
        PakbonPrintAgent.objects.create(
            tenant=self.other_tenant, label="Printer", token_hash="b" * 64
        )

        self._draai()

        self.assertTrue(self.tenant.oven_screen_enabled)
        self.assertFalse(self.tenant.pakbon_print_enabled)
        self.assertFalse(self.other_tenant.oven_screen_enabled)
        self.assertTrue(self.other_tenant.pakbon_print_enabled)

    def test_ingetrokken_apparaat_zet_niets_aan(self) -> None:
        from django.utils import timezone

        OvenScreenDevice.objects.create(
            tenant=self.tenant, label="Oven", token_hash="c" * 64, revoked_at=timezone.now()
        )

        self._draai()

        self.assertFalse(self.tenant.oven_screen_enabled)


class AanmeldcommandoMetSchakelaarUitTests(TwoTenantTestCase):
    """Beide aanmeldcommando's geven een nette melding, geen traceback, en maken niets aan."""

    def _roep(self, commando: str) -> None:
        from io import StringIO

        from django.core.management import call_command

        call_command(
            commando,
            "issue",
            "--tenant",
            self.tenant.slug,
            "--label",
            "apparaat",
            stdout=StringIO(),
            stderr=StringIO(),
        )

    def test_ovenscherm_commando_weigert_netjes(self) -> None:
        from django.core.management.base import CommandError

        with self.assertRaisesMessage(CommandError, "oven_screen_enabled"):
            self._roep("provision_oven_screen")
        self.assertFalse(OvenScreenDevice.objects.for_tenant(self.tenant).exists())

    def test_print_agent_commando_weigert_netjes(self) -> None:
        from django.core.management.base import CommandError

        with self.assertRaisesMessage(CommandError, "pakbon_print_enabled"):
            self._roep("provision_pakbon_print_agent")
        self.assertFalse(PakbonPrintAgent.objects.for_tenant(self.tenant).exists())
