"""Tests voor de printerkeuze per soort bon (PLAN_BONPRINTERS C2, ADR-0024 Regel 1).

De vier opstellingen van de productowner (26 nov 2026) zijn elk een test.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice, ProductieSoort
from kassa.models_bonprinter import BonPrinter, PrintRoute
from kassa.services.bonroute import printers_voor

KLANTBON = None


class BonrouteTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.p1 = BonPrinter.objects.create(tenant=self.tenant, naam="P1 Balie")
        self.p2 = BonPrinter.objects.create(tenant=self.tenant, naam="P2 Keuken")
        self.bar = ProductieSoort.objects.create(tenant=self.tenant, naam="Bar")
        self.keuken = ProductieSoort.objects.create(tenant=self.tenant, naam="Keuken/coupes")
        self.scherm = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="h1", label="Balie 1"
        )

    def _route(self, soort: ProductieSoort | None, printer: BonPrinter) -> None:
        PrintRoute.objects.create(tenant=self.tenant, productie_soort=soort, printer=printer)

    def _alle_soorten(self) -> list[ProductieSoort | None]:
        return [KLANTBON, self.bar, self.keuken]

    def test_opstelling_1_scherm_is_1_printer(self) -> None:
        self._route(self.bar, self.p1)
        self.scherm.alles_naar_printer = self.p2
        self.scherm.save()
        for soort in self._alle_soorten():
            self.assertEqual(printers_voor(self.tenant, soort, self.scherm), [self.p2])

    def test_opstelling_alles_naar_1_printer(self) -> None:
        for soort in self._alle_soorten():
            self._route(soort, self.p1)
        for soort in self._alle_soorten():
            self.assertEqual(printers_voor(self.tenant, soort, self.scherm), [self.p1])

    def test_opstelling_alles_naar_2_printers(self) -> None:
        for soort in self._alle_soorten():
            self._route(soort, self.p1)
            self._route(soort, self.p2)
        for soort in self._alle_soorten():
            self.assertEqual(printers_voor(self.tenant, soort, self.scherm), [self.p1, self.p2])

    def test_opstelling_per_soort(self) -> None:
        self._route(KLANTBON, self.p1)
        self._route(self.bar, self.p1)
        self._route(self.keuken, self.p2)
        self.assertEqual(printers_voor(self.tenant, KLANTBON, self.scherm), [self.p1])
        self.assertEqual(printers_voor(self.tenant, self.bar, self.scherm), [self.p1])
        self.assertEqual(printers_voor(self.tenant, self.keuken, self.scherm), [self.p2])

    def test_geen_route_is_geen_printer(self) -> None:
        self._route(self.bar, self.p1)
        self.assertEqual(printers_voor(self.tenant, self.keuken, self.scherm), [])

    def test_zonder_toestel_gelden_de_routes(self) -> None:
        self._route(self.bar, self.p2)
        self.assertEqual(printers_voor(self.tenant, self.bar), [self.p2])

    def test_uitgezette_printer_telt_niet_mee(self) -> None:
        self._route(self.bar, self.p1)
        self._route(self.bar, self.p2)
        self.p2.actief = False
        self.p2.save()
        self.assertEqual(printers_voor(self.tenant, self.bar, self.scherm), [self.p1])

    def test_uitgezette_vaste_printer_valt_terug_op_routes(self) -> None:
        self._route(self.bar, self.p1)
        self.scherm.alles_naar_printer = self.p2
        self.scherm.save()
        self.p2.actief = False
        self.p2.save()
        self.assertEqual(printers_voor(self.tenant, self.bar, self.scherm), [self.p1])

    def test_vaste_printer_weg_laat_toestel_de_routes_volgen(self) -> None:
        self._route(self.bar, self.p1)
        self.scherm.alles_naar_printer = self.p2
        self.scherm.save()
        self.p2.delete()
        self.scherm.refresh_from_db()
        self.assertIsNone(self.scherm.alles_naar_printer)
        self.assertEqual(printers_voor(self.tenant, self.bar, self.scherm), [self.p1])

    def test_andere_bakkerij_lekt_niet(self) -> None:
        vreemd = BonPrinter.objects.create(tenant=self.other_tenant, naam="Vreemd")
        vreemde_soort = ProductieSoort.objects.create(tenant=self.other_tenant, naam="Bar")
        PrintRoute.objects.create(
            tenant=self.other_tenant, productie_soort=vreemde_soort, printer=vreemd
        )
        PrintRoute.objects.create(tenant=self.other_tenant, productie_soort=None, printer=vreemd)
        self.assertEqual(printers_voor(self.tenant, KLANTBON, self.scherm), [])
        self.assertEqual(printers_voor(self.tenant, vreemde_soort, self.scherm), [])
        self.scherm.alles_naar_printer = vreemd
        self.scherm.save()
        self.assertEqual(printers_voor(self.tenant, self.bar, self.scherm), [])

    def test_route_naar_printer_van_andere_bakkerij_valt_af_in_validatie(self) -> None:
        vreemd = BonPrinter.objects.create(tenant=self.other_tenant, naam="Vreemd")
        route = PrintRoute(tenant=self.tenant, productie_soort=self.bar, printer=vreemd)
        with self.assertRaises(ValidationError) as fout:
            route.full_clean()
        self.assertIn("printer", fout.exception.message_dict)

    def test_dubbele_route_kan_niet(self) -> None:
        self._route(self.bar, self.p1)
        self._route(KLANTBON, self.p1)
        for soort in (self.bar, KLANTBON):
            with self.assertRaises(IntegrityError), transaction.atomic():
                self._route(soort, self.p1)

    def test_printernaam_uniek_per_bakkerij(self) -> None:
        BonPrinter.objects.create(tenant=self.other_tenant, naam="P1 Balie")
        with self.assertRaises(IntegrityError), transaction.atomic():
            BonPrinter.objects.create(tenant=self.tenant, naam="P1 Balie")
