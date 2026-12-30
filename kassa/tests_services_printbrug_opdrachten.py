"""Tests voor uitlenen en terugmelden van printopdrachten (PLAN_BONPRINTERS C5b, ADR-0024)."""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from kassa.models_bonprinter import BonPrinter, PrintJob
from kassa.services.printbrug import maak_printbrug
from kassa.services.printbrug_opdrachten import (
    CADEAUBON_GELDIG,
    MAX_PER_KEER,
    MAX_POGINGEN,
    haal_opdrachten,
    meld_resultaat,
)


class PrintbrugOpdrachtenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.printer = BonPrinter.objects.create(tenant=self.tenant, naam="Balie")
        self.brug = maak_printbrug(tenant=self.tenant, naam="A", actor=self.user).brug
        self.reserve = maak_printbrug(tenant=self.tenant, naam="B", actor=self.user).brug

    def _job(
        self, sleutel: str = "j1", tenant: Tenant | None = None, printer: BonPrinter | None = None
    ) -> PrintJob:
        return PrintJob.objects.create(
            tenant=tenant or self.tenant,
            printer=printer or self.printer,
            soort="Bar",
            inhoud=b"\x1b@x",
            sleutel=sleutel,
        )

    def test_uitlenen_geeft_lease_en_een_tweede_brug_krijgt_hem_niet(self) -> None:
        job = self._job()
        self.assertEqual(
            haal_opdrachten(tenant=self.tenant, brug=self.brug, app_versie="1.0"), [job]
        )
        job.refresh_from_db()
        self.assertEqual((job.status, job.brug, job.pogingen), ("geleased", self.brug, 1))
        self.assertEqual(haal_opdrachten(tenant=self.tenant, brug=self.reserve), [])
        self.brug.refresh_from_db()
        self.assertEqual(self.brug.app_versie, "1.0")
        self.assertIsNotNone(self.brug.laatst_gezien_at)

    def test_verlopen_lease_gaat_naar_de_reserve(self) -> None:
        job = self._job()
        haal_opdrachten(tenant=self.tenant, brug=self.brug)
        PrintJob.objects.filter(pk=job.pk).update(lease_tot=timezone.now() - timedelta(seconds=1))
        self.assertEqual(haal_opdrachten(tenant=self.tenant, brug=self.reserve), [job])
        self.assertIsNone(
            meld_resultaat(tenant=self.tenant, brug=self.brug, job_id=job.pk, geprint=True)
        )

    def test_geprint_is_eindpunt_en_zet_printerstatus(self) -> None:
        job = self._job()
        haal_opdrachten(tenant=self.tenant, brug=self.brug)
        uit = meld_resultaat(tenant=self.tenant, brug=self.brug, job_id=job.pk, geprint=True)
        assert uit is not None
        self.assertEqual(uit.status, "geprint")
        self.assertEqual(haal_opdrachten(tenant=self.tenant, brug=self.brug), [])
        self.printer.refresh_from_db()
        self.assertEqual(self.printer.laatste_status, "ok")

    def test_mislukt_gaat_terug_naar_wacht_tot_de_grens(self) -> None:
        job = self._job()
        for poging in range(1, MAX_POGINGEN + 1):
            haal_opdrachten(tenant=self.tenant, brug=self.brug)
            uit = meld_resultaat(
                tenant=self.tenant,
                brug=self.brug,
                job_id=job.pk,
                geprint=False,
                printerstatus="papier_op",
                melding="Papier op",
            )
            assert uit is not None
            self.assertEqual(uit.status, "fout" if poging == MAX_POGINGEN else "wacht")
        self.printer.refresh_from_db()
        self.assertEqual(self.printer.laatste_status, "papier_op")
        self.assertEqual(haal_opdrachten(tenant=self.tenant, brug=self.brug), [])

    def test_hooguit_max_per_keer_oudste_eerst(self) -> None:
        jobs = [self._job(f"j{i}") for i in range(MAX_PER_KEER + 2)]
        self.assertEqual(haal_opdrachten(tenant=self.tenant, brug=self.brug), jobs[:MAX_PER_KEER])

    def test_uitgezette_printer_en_andere_tenant_worden_niet_uitgeleend(self) -> None:
        uit = BonPrinter.objects.create(tenant=self.tenant, naam="Uit", actief=False)
        self._job("a", printer=uit)
        vreemd = BonPrinter.objects.create(tenant=self.other_tenant, naam="Vreemd")
        vreemde_job = self._job("b", tenant=self.other_tenant, printer=vreemd)
        self.assertEqual(haal_opdrachten(tenant=self.tenant, brug=self.brug), [])
        self.assertIsNone(
            meld_resultaat(tenant=self.tenant, brug=self.brug, job_id=vreemde_job.pk, geprint=True)
        )

    def test_la_wordt_niet_opnieuw_geprobeerd(self) -> None:
        job = self._job("la1")
        PrintJob.objects.filter(pk=job.pk).update(soort="La")
        haal_opdrachten(tenant=self.tenant, brug=self.brug)
        meld_resultaat(tenant=self.tenant, brug=self.brug, job_id=job.pk, geprint=False)
        job.refresh_from_db()
        self.assertEqual(job.status, "fout")

    def test_te_late_la_gaat_er_niet_meer_uit(self) -> None:
        job = self._job("la2")
        PrintJob.objects.filter(pk=job.pk).update(
            soort="La", created_at=timezone.now() - timedelta(seconds=30)
        )
        self.assertEqual(haal_opdrachten(tenant=self.tenant, brug=self.brug), [])
        job.refresh_from_db()
        self.assertEqual((job.status, job.foutmelding), ("fout", "te laat"))

    def test_te_late_cadeaubon_gaat_er_niet_meer_uit_en_de_code_is_weg(self) -> None:
        """Een bon met geldige code komt niet uren later uit de printer (koude blik trein)."""
        job = self._job("bon1")
        PrintJob.objects.filter(pk=job.pk).update(
            soort="Cadeaubon",
            created_at=timezone.now() - CADEAUBON_GELDIG - timedelta(seconds=1),
        )
        self.assertEqual(haal_opdrachten(tenant=self.tenant, brug=self.brug), [])
        job.refresh_from_db()
        self.assertEqual((job.status, job.foutmelding), ("fout", "te laat"))
        self.assertEqual(bytes(job.inhoud), b"")

    def test_verse_cadeaubon_gaat_gewoon_uit(self) -> None:
        job = self._job("bon2")
        PrintJob.objects.filter(pk=job.pk).update(soort="Cadeaubon")
        self.assertEqual(haal_opdrachten(tenant=self.tenant, brug=self.brug), [job])
