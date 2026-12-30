"""Tests voor de maandelijkse cron ``archiveer_massabalans_periode``.

Hoekstenen: archiveert de VORIGE kalendermaand (klok bevroren), idempotent op periode-niveau
(dubbele cron-fire maakt geen extra archief), en demo-/lege-tenants worden overgeslagen.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import override_settings

from core.models import Tenant
from core.test_base import AgendaEnBioAanMixin, FrozenTimeMixin, TwoTenantTestCase
from recipes.models import Ingredient
from sourcing.models import MassabalansArchief
from sourcing.tests.test_services_massabalans import MassabalansTestMixin

# FrozenTimeMixin bevriest op 2026-05-06 -> de vorige kalendermaand is april 2026.
VORIGE_START = date(2026, 4, 1)
VORIGE_END = date(2026, 4, 30)
IN_VORIGE_MAAND = date(2026, 4, 15)


class ArchiveerMassabalansPeriodeCommandTests(
    AgendaEnBioAanMixin, MassabalansTestMixin, FrozenTimeMixin, TwoTenantTestCase
):
    def setUp(self) -> None:
        super().setUp()
        # Bio-activiteit in de vorige maand (april) zodat de massabalans niet leeg is.
        self._maak_bio_product()
        self._levering(Decimal("50000"), "g", IN_VORIGE_MAAND)
        self._order(qty=2, status="completed", production_date=IN_VORIGE_MAAND)

    def _run(self) -> str:
        out = StringIO()
        call_command("archiveer_massabalans_periode", stdout=out)
        return out.getvalue()

    def test_archiveert_vorige_kalendermaand(self) -> None:
        self._run()
        archieven = MassabalansArchief.objects.for_tenant(self.tenant)
        self.assertEqual(archieven.count(), 1)
        archief = archieven.get()
        self.assertEqual(archief.periode_start, VORIGE_START)
        self.assertEqual(archief.periode_end, VORIGE_END)

    def test_tenant_zonder_bio_overgeslagen(self) -> None:
        """other_tenant heeft geen bio-ingredienten -> lege massabalans -> geen archief."""
        self._run()
        self.assertEqual(MassabalansArchief.objects.for_tenant(self.other_tenant).count(), 0)

    def test_idempotent_dubbele_fire_geen_extra_archief(self) -> None:
        self._run()
        self._run()
        self.assertEqual(MassabalansArchief.objects.for_tenant(self.tenant).count(), 1)

    def test_demo_tenant_overgeslagen(self) -> None:
        demo = Tenant.objects.create(
            name="Demo Bakkerij",
            slug="demo-bk",
            domain="demo.example.com",
            domain_verified=True,
        )
        Ingredient.objects.create(tenant=demo, name="Bio Demo Bloem", is_organic=True)
        with override_settings(DEMO_TENANT_DOMAINS=["demo.example.com"]):
            self._run()
        self.assertEqual(MassabalansArchief.objects.for_tenant(demo).count(), 0)
