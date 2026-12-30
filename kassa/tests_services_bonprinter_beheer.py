"""Tests voor het inrichten van bonprinters vanuit de backoffice (PLAN_BONPRINTERS C6)."""

from __future__ import annotations

from django.core.exceptions import ValidationError

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from kassa.models import (
    BonPrinter,
    KassaSettings,
    KassaTrustedDevice,
    PrintJob,
    PrintRoute,
    ProductieSoort,
)
from kassa.services.bonprinter_beheer import (
    bewaar_printer,
    bewaar_soort,
    verwijder_printer,
    verwijder_soort,
    zet_printinstellingen,
    zet_routes,
    zet_schermprinter,
)


class BonprinterBeheerTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.printer = bewaar_printer(
            tenant=self.tenant,
            actor=self.user,
            gegevens={"naam": " Bar ", "adres": " 192.168.2.222 ", "heeft_kassalade": True},
        )
        self.vreemde_printer = BonPrinter.objects.create(tenant=self.other_tenant, naam="Bar")
        self.bar = bewaar_soort(tenant=self.tenant, actor=self.user, naam="Bar", volgorde=1)

    def _acties(self) -> list[str]:
        return list(
            ActivityLog.objects.filter(tenant=self.tenant)
            .order_by("id")
            .values_list("action", flat=True)
        )

    def test_printer_aanmaken_en_wijzigen_logt_de_wijziging(self) -> None:
        self.assertEqual((self.printer.naam, self.printer.adres), ("Bar", "192.168.2.222"))
        bewaar_printer(
            tenant=self.tenant,
            actor=self.user,
            printer_id=self.printer.pk,
            gegevens={"tekens_per_regel": 32, "onbekend_veld": "genegeerd"},
        )
        self.printer.refresh_from_db()
        self.assertEqual(self.printer.tekens_per_regel, 32)
        log = ActivityLog.objects.get(tenant=self.tenant, action="bonprinter_gewijzigd")
        self.assertEqual(log.changes, {"tekens_per_regel": {"old": "48", "new": "32"}})
        self.assertIn("bonprinter_aangemaakt", self._acties())

    def test_printer_ongeldig_of_van_andere_bakkerij(self) -> None:
        with self.assertRaises(ValidationError):
            bewaar_printer(tenant=self.tenant, actor=self.user, gegevens={"naam": "Bar"})
        with self.assertRaises(BonPrinter.DoesNotExist):
            bewaar_printer(
                tenant=self.tenant,
                actor=self.user,
                printer_id=self.vreemde_printer.pk,
                gegevens={"naam": "Overgenomen"},
            )
        with self.assertRaises(BonPrinter.DoesNotExist):
            verwijder_printer(
                tenant=self.tenant, actor=self.user, printer_id=self.vreemde_printer.pk
            )

    def test_printer_verwijderen_neemt_routes_en_opdrachten_mee(self) -> None:
        zet_routes(tenant=self.tenant, actor=self.user, routes={self.bar.pk: {self.printer.pk}})
        PrintJob.objects.create(
            tenant=self.tenant, printer=self.printer, soort="Bar", inhoud=b"x", sleutel="k"
        )
        self.assertEqual(
            verwijder_printer(tenant=self.tenant, actor=self.user, printer_id=self.printer.pk),
            "Bar",
        )
        self.assertFalse(PrintRoute.objects.for_tenant(self.tenant).exists())
        self.assertFalse(PrintJob.objects.for_tenant(self.tenant).exists())
        self.assertIn("bonprinter_verwijderd", self._acties())

    def test_soort_hernoemen_verwijderen_en_unieke_naam(self) -> None:
        bewaar_soort(
            tenant=self.tenant,
            actor=self.user,
            naam="Bar & koffie",
            volgorde=2,
            soort_id=self.bar.pk,
        )
        self.bar.refresh_from_db()
        self.assertEqual((self.bar.naam, self.bar.volgorde), ("Bar & koffie", 2))
        with self.assertRaises(ValidationError):
            bewaar_soort(tenant=self.tenant, actor=self.user, naam="Bar & koffie")
        bewaar_soort(tenant=self.other_tenant, actor=self.other_user, naam="Bar & koffie")
        self.assertEqual(
            verwijder_soort(tenant=self.tenant, actor=self.user, soort_id=self.bar.pk),
            "Bar & koffie",
        )
        self.assertFalse(ProductieSoort.objects.for_tenant(self.tenant).exists())
        acties = self._acties()
        for actie in ("productiesoort_aangemaakt", "productiesoort_gewijzigd"):
            self.assertIn(actie, acties)
        self.assertIn("productiesoort_verwijderd", acties)

    def test_routes_vervangen_de_hele_tabel(self) -> None:
        keuken = BonPrinter.objects.create(tenant=self.tenant, naam="Keuken")
        zet_routes(
            tenant=self.tenant,
            actor=self.user,
            routes={self.bar.pk: {self.printer.pk, keuken.pk}, None: {self.printer.pk}},
        )
        self.assertEqual(PrintRoute.objects.for_tenant(self.tenant).count(), 3)
        zet_routes(tenant=self.tenant, actor=self.user, routes={None: {keuken.pk}})
        [route] = PrintRoute.objects.for_tenant(self.tenant)
        self.assertEqual((route.productie_soort, route.printer), (None, keuken))
        log = (
            ActivityLog.objects.filter(tenant=self.tenant, action="printroutes_gewijzigd")
            .order_by("id")
            .last()
        )
        assert log is not None
        self.assertEqual(log.changes["routes"]["new"], "Klantbon -> Keuken")

    def test_routes_met_vreemde_printer_of_soort_veranderen_niets(self) -> None:
        zet_routes(tenant=self.tenant, actor=self.user, routes={None: {self.printer.pk}})
        vreemde_soort = ProductieSoort.objects.create(tenant=self.other_tenant, naam="X")
        fout: list[dict[int | None, set[int]]] = [
            {self.bar.pk: {self.vreemde_printer.pk}},
            {vreemde_soort.pk: {self.printer.pk}},
        ]
        for routes in fout:
            with self.assertRaises(ValueError):
                zet_routes(tenant=self.tenant, actor=self.user, routes=routes)
        self.assertEqual(PrintRoute.objects.for_tenant(self.tenant).count(), 1)

    def test_scherm_alles_naar_een_printer_en_terug(self) -> None:
        scherm = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="h1", label="Balie 1"
        )
        zet_schermprinter(
            tenant=self.tenant, actor=self.user, apparaat_id=scherm.pk, printer_id=self.printer.pk
        )
        scherm.refresh_from_db()
        self.assertEqual(scherm.alles_naar_printer, self.printer)
        zet_schermprinter(
            tenant=self.tenant, actor=self.user, apparaat_id=scherm.pk, printer_id=None
        )
        scherm.refresh_from_db()
        self.assertIsNone(scherm.alles_naar_printer)
        self.assertEqual(self._acties().count("schermprinter_gewijzigd"), 2)
        with self.assertRaises(BonPrinter.DoesNotExist):
            zet_schermprinter(
                tenant=self.tenant,
                actor=self.user,
                apparaat_id=scherm.pk,
                printer_id=self.vreemde_printer.pk,
            )

    def test_printinstellingen(self) -> None:
        zet_printinstellingen(
            tenant=self.tenant, actor=self.user, klantbon_printen="altijd", la_bij_contant=False
        )
        instellingen = KassaSettings.objects.get(tenant=self.tenant)
        self.assertEqual(
            (instellingen.klantbon_printen, instellingen.la_bij_contant), ("altijd", False)
        )
        self.assertIn("printinstellingen_gewijzigd", self._acties())
        with self.assertRaises(ValueError):
            zet_printinstellingen(
                tenant=self.tenant, actor=self.user, klantbon_printen="soms", la_bij_contant=True
            )
