"""Kassa-endpoints en storingsmeldingen van de bonprinters (PLAN_BONPRINTERS C7, ADR-0024)."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase
from kassa.models import KassaSettings
from kassa.models_bonprinter import BonPrinter, PrintJob, PrintRoute
from kassa.services.checkout import checkout_counter_sale
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, enroll_device
from kassa.tests_korting_verkooppaden import _kassier
from orders.models import Order
from products.models import Product

LA_PULS = b"\x1bp\x00\x19\xfa"


@override_settings(ALLOWED_HOSTS=["*"])
class KassaBonprinterViewTests(MadeFlowTestCase):
    kassa_host: str
    product: Product
    cashier: User

    def setUp(self) -> None:
        super().setUp()
        self.kassa = _kassier(self, "kassaprint")
        self.balie = BonPrinter.objects.create(
            tenant=self.tenant, naam="Balie", heeft_kassalade=True
        )
        PrintRoute.objects.create(tenant=self.tenant, productie_soort=None, printer=self.balie)
        self.order = checkout_counter_sale(
            tenant=self.tenant,
            lines=[{"product_id": self.product.pk, "quantity": 1}],
            method="pin",
            idempotency_key=uuid4(),
        ).order

    def _post(self, pad: str, client: Client | None = None, **body: Any) -> Any:
        return (client or self.kassa).post(
            pad, data=json.dumps(body), content_type="application/json", HTTP_HOST=self.kassa_host
        )

    def test_printstatus(self) -> None:
        data = self.kassa.get("/api/printstatus/", HTTP_HOST=self.kassa_host).json()
        self.assertEqual((data["actief"], data["klantbon"]), (True, "vragen"))

    def test_bon_printen_maakt_elke_keer_een_nieuwe_klantbon(self) -> None:
        for _ in range(2):
            response = self._post("/api/bon-printen/", order_id=self.order.pk)
            self.assertEqual(response.json(), {"opdrachten": 1, "meldingen": []})
        jobs = PrintJob.objects.for_tenant(self.tenant).filter(soort="Klantbon")
        self.assertEqual(jobs.count(), 2)
        self.assertIn(self.order.order_number.encode(), bytes(jobs.first().inhoud))  # type: ignore[union-attr]

    def test_bon_printen_van_andere_bakkerij_geeft_404(self) -> None:
        andere = Tenant.objects.create(name="Ander", slug="ander")
        Order.objects.filter(pk=self.order.pk).update(tenant=andere)
        self.assertEqual(self._post("/api/bon-printen/", order_id=self.order.pk).status_code, 404)
        self.assertEqual(self._post("/api/bon-printen/", order_id="abc").status_code, 400)

    def test_bon_printen_zonder_printer_meldt_dat(self) -> None:
        PrintRoute.objects.all().delete()
        data = self._post("/api/bon-printen/", order_id=self.order.pk).json()
        self.assertEqual(data, {"opdrachten": 0, "meldingen": ["Geen printer voor Klantbon"]})

    def test_la_open_stuurt_de_puls_en_logt(self) -> None:
        self.assertEqual(self._post("/api/la-open/").json()["opdrachten"], 1)
        job = PrintJob.objects.for_tenant(self.tenant).get(soort="La")
        self.assertEqual(bytes(job.inhoud), LA_PULS)
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="kassalade_geopend").exists()
        )

    def test_zonder_kassarol_geweigerd(self) -> None:
        anoniem = Client()
        self.assertNotEqual(self._post("/api/la-open/", client=anoniem).status_code, 200)
        self.assertFalse(PrintJob.objects.for_tenant(self.tenant).filter(soort="La").exists())

    def test_afrekenen_volgt_de_vaste_printer_van_het_toestel(self) -> None:
        tweede = BonPrinter.objects.create(tenant=self.tenant, naam="Terras")
        toestel = enroll_device(self.tenant, self.cashier, "tok-terras", label="Terras")
        toestel.alles_naar_printer = tweede
        toestel.save()
        KassaSettings.objects.update_or_create(
            tenant=self.tenant, defaults={"klantbon_printen": "altijd"}
        )
        self.kassa.cookies[DEVICE_TOKEN_COOKIE] = "tok-terras"
        response = self._post(
            "/api/checkout/",
            lines=[{"product_id": self.product.pk, "quantity": 1}],
            method="pin",
            idempotency_key=str(uuid4()),
        )
        self.assertEqual(response.status_code, 200, response.content)
        job = PrintJob.objects.for_tenant(self.tenant).get(order_id=response.json()["order_id"])
        self.assertEqual(job.printer, tweede)

    def test_kassascherm_laadt_de_bonprinterknoppen(self) -> None:
        html = self.kassa.get("/", HTTP_HOST=self.kassa_host).content.decode()
        for stuk in (
            "js/kassa/bonprinter.js",
            "css/kassa/bonprinter.css",
            'class="k-bonprinter-balk"',
            "$store.bonprinter.laOpen()",
            "$store.bonprinter.vraagBon(result && result.order_id)",
            "$store.bonprinter.bonPrinten(order.id)",
            "$store.bonprinter.bonPrinten(zaalActief.order_id)",
        ):
            with self.subTest(stuk=stuk):
                self.assertIn(stuk, html)

    # De kassa meldt pas "La is open" als de puls er echt uit is (productowner 30 nov).

    def test_la_open_geeft_de_opdracht_en_zijn_stand(self) -> None:
        job_id = self._post("/api/la-open/").json()["jobs"][0]
        pad = f"/api/printopdracht/{job_id}/"
        data = self.kassa.get(pad, HTTP_HOST=self.kassa_host).json()
        self.assertEqual(data, {"status": "wacht", "printer": "Balie"})
        PrintJob.objects.filter(pk=job_id).update(status="geprint")
        data = self.kassa.get(pad, HTTP_HOST=self.kassa_host).json()
        self.assertEqual(data["status"], "geprint")

    def test_opdracht_van_andere_bakkerij_geeft_404(self) -> None:
        andere = Tenant.objects.create(name="Ander", slug="ander-la")
        printer = BonPrinter.objects.create(tenant=andere, naam="Daar")
        job = PrintJob.objects.create(
            tenant=andere, printer=printer, soort="La", inhoud=LA_PULS, sleutel="x"
        )
        pad = f"/api/printopdracht/{job.pk}/"
        self.assertEqual(self.kassa.get(pad, HTTP_HOST=self.kassa_host).status_code, 404)
