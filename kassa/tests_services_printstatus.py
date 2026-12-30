"""Storingsmeldingen voor de kassa van de bonprinters (PLAN_BONPRINTERS C7, ADR-0024)."""

from __future__ import annotations

from datetime import timedelta

from django.test import RequestFactory
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from kassa.models import ProductieSoort
from kassa.models_bonprinter import BonPrinter, PrintBrug, PrintJob, PrintRoute
from kassa.services import printstatus
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, enroll_device, toestel_van

LA_PULS = b"\x1bp\x00\x19\xfa"


class PrintstatusTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.balie = BonPrinter.objects.create(
            tenant=self.tenant, naam="Balie", heeft_kassalade=True, laatste_status="ok"
        )
        PrintRoute.objects.create(tenant=self.tenant, productie_soort=None, printer=self.balie)
        PrintBrug.objects.create(
            tenant=self.tenant, naam="Tablet", token_hash="a" * 64, laatst_gezien_at=timezone.now()
        )

    def test_zaak_zonder_printers_ziet_niets(self) -> None:
        andere = Tenant.objects.create(name="Ander", slug="ander")
        self.assertEqual(printstatus.voor_kassa(andere).als_dict()["actief"], False)

    def test_alles_goed_geeft_geen_meldingen(self) -> None:
        status = printstatus.voor_kassa(self.tenant)
        self.assertEqual(
            (status.actief, status.klantbon, status.kan_la_open, status.meldingen),
            (True, "vragen", True, []),
        )

    def test_papier_op_soort_zonder_printer_en_stille_brug(self) -> None:
        BonPrinter.objects.filter(pk=self.balie.pk).update(laatste_status="papier_op")
        ProductieSoort.objects.create(tenant=self.tenant, naam="Keuken")
        PrintBrug.objects.update(laatst_gezien_at=timezone.now() - timedelta(minutes=5))
        self.assertEqual(
            printstatus.voor_kassa(self.tenant).meldingen,
            [
                "Balie: papier op",
                "Geen printer voor Keuken",
                "Geen printbrug gezien: start de kassa-app op het printtoestel.",
            ],
        )

    def test_vaste_printer_van_het_toestel_dekt_elke_soort(self) -> None:
        ProductieSoort.objects.create(tenant=self.tenant, naam="Keuken")
        toestel = enroll_device(self.tenant, self.user, "tok-scherm", label="Scherm 1")
        toestel.alles_naar_printer = self.balie
        toestel.save()
        self.assertEqual(printstatus.voor_kassa(self.tenant, toestel).meldingen, [])

    def test_bon_die_te_lang_wacht(self) -> None:
        job = PrintJob.objects.create(
            tenant=self.tenant, printer=self.balie, soort="Klantbon", inhoud=b"x", sleutel="k"
        )
        PrintJob.objects.filter(pk=job.pk).update(created_at=timezone.now() - timedelta(minutes=3))
        self.assertEqual(
            printstatus.voor_kassa(self.tenant).meldingen, ["1 bon(nen) wachten op de printer."]
        )


class ToestelVanTests(MadeFlowTestCase):
    def test_toestel_uit_de_cookie_van_deze_bakkerij(self) -> None:
        toestel = enroll_device(self.tenant, self.user, "tok-balie", label="Balie")
        verzoek = RequestFactory().get("/", HTTP_COOKIE=f"{DEVICE_TOKEN_COOKIE}=tok-balie")
        self.assertIsNone(toestel_van(verzoek))  # zonder tenant op het verzoek: niets
        verzoek.tenant = self.tenant  # type: ignore[attr-defined]
        self.assertEqual(toestel_van(verzoek), toestel)
        verzoek.tenant = Tenant.objects.create(name="Ander", slug="ander")  # type: ignore[attr-defined]
        self.assertIsNone(toestel_van(verzoek))
