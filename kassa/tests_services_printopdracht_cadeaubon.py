"""Printopdrachten voor de cadeaubon: de bon zelf na een verkoop, het restsaldo na inwisselen."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from core.test_base import TwoTenantTestCase
from kassa.models import KassaSettings
from kassa.models_bonprinter import BonPrinter, PrintBrug, PrintJob, PrintRoute
from kassa.services import printopdracht
from kassa.services.balierekening import open_balierekening
from kassa.services.cadeaubon import wissel_cadeaubon_in
from kassa.services.printbrug_opdrachten import haal_opdrachten, meld_resultaat
from kassa.services.printopdracht import CADEAUBON, cadeaubonnen, klantbon
from orders.models import Order
from vouchers.services.issuance import vouchers_for_order
from vouchers.tests_hulp import maak_bon, maak_bonproduct, maak_product, verkoop, zet_bonnen_aan


class CadeaubonPrintTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        self.printer = BonPrinter.objects.create(tenant=self.tenant, naam="Balie")
        PrintRoute.objects.create(tenant=self.tenant, productie_soort=None, printer=self.printer)
        self.bonproduct = maak_bonproduct(self.tenant, self.price_category, "25.00")
        self.coupe = maak_product(self.tenant, self.price_category, self.vat_laag)

    def _bonjobs(self) -> list[PrintJob]:
        return list(PrintJob.objects.for_tenant(self.tenant).filter(soort=CADEAUBON).order_by("pk"))

    def test_bonverkoop_print_per_bon_een_cadeaubon_ook_als_de_klantbon_uit_staat(self) -> None:
        KassaSettings.objects.update_or_create(
            tenant=self.tenant, defaults={"klantbon_printen": "nooit"}
        )
        order = verkoop(self.tenant, [{"product_id": self.bonproduct.pk, "quantity": 2}]).order
        jobs = self._bonjobs()
        self.assertEqual(len(jobs), 2)
        codes = [b.code for b in vouchers_for_order(order)]
        for job, code in zip(jobs, codes, strict=True):
            inhoud = bytes(job.inhoud)
            self.assertIn(code.encode("ascii"), inhoud)
            self.assertIn(b"CADEAUBON", inhoud)
            self.assertIn(b"25,00", inhoud)
            self.assertEqual(job.order, order)

    def test_opnieuw_aanmaken_met_dezelfde_sleutel_print_niet_dubbel(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.bonproduct.pk, "quantity": 1}]).order
        cadeaubonnen(tenant=self.tenant, order=order, sleutel=f"afgerekend:{order.pk}")
        self.assertEqual(len(self._bonjobs()), 1)

    def test_opnieuw_printen_met_een_nieuwe_sleutel_geeft_een_nieuwe_bon(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.bonproduct.pk, "quantity": 1}]).order
        uit = cadeaubonnen(tenant=self.tenant, order=order, sleutel=f"knop:{uuid4().hex}")
        self.assertEqual(len(uit.jobs), 1)
        self.assertEqual(len(self._bonjobs()), 2)

    def test_verkoop_zonder_bon_print_geen_cadeaubon(self) -> None:
        verkoop(self.tenant, [{"product_id": self.coupe.pk, "quantity": 1}])
        self.assertEqual(self._bonjobs(), [])

    def test_zonder_printer_meldt_de_uitkomst_dat_de_cadeaubon_niet_geprint_is(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.bonproduct.pk, "quantity": 1}]).order
        PrintRoute.objects.for_tenant(self.tenant).delete()
        uit = cadeaubonnen(tenant=self.tenant, order=order, sleutel="knop:x")
        self.assertEqual((uit.jobs, uit.zonder_printer), ([], [CADEAUBON]))

    def test_bon_van_een_andere_bakkerij_wordt_niet_geprint(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.bonproduct.pk, "quantity": 1}]).order
        zet_bonnen_aan(self.other_tenant)
        uit = cadeaubonnen(tenant=self.other_tenant, order=order, sleutel="knop:y")
        self.assertEqual(uit.jobs, [])

    def test_klantbon_na_inwisselen_toont_het_restsaldo(self) -> None:
        maak_bon(self.tenant, "7K2M-9XQP-4HTD", "25.00")
        tafel = open_balierekening(
            tenant=self.tenant,
            actor=self.user,
            lines=[{"product_id": self.coupe.pk, "quantity": 2}],
            idempotency_key=uuid4(),
        )
        wissel_cadeaubon_in(
            tenant=self.tenant, actor=self.user, table_id=tafel.pk, code="7K2M-9XQP-4HTD"
        )
        order = Order.objects.get(pk=tafel.current_order_id or 0)
        uit = klantbon(tenant=self.tenant, order=order, sleutel="knop:z")
        tekst = bytes(uit.jobs[0].inhoud).decode("cp858", "replace")
        rest = f"{Decimal('25.00') - order.total:.2f}".replace(".", ",")
        self.assertIn("Nog op bon ...4HTD", tekst)
        self.assertIn(rest, tekst)
        self.assertNotIn("7K2M-9XQP", tekst)

    def test_geprinte_cadeaubon_bewaart_de_code_niet_in_de_printwachtrij(self) -> None:
        verkoop(self.tenant, [{"product_id": self.bonproduct.pk, "quantity": 1}])
        brug = PrintBrug.objects.create(tenant=self.tenant, naam="Brug", token_hash="h")
        (job,) = (j for j in haal_opdrachten(tenant=self.tenant, brug=brug) if j.soort == CADEAUBON)
        meld_resultaat(tenant=self.tenant, brug=brug, job_id=job.pk, geprint=True)
        job.refresh_from_db()
        self.assertEqual((job.status, bytes(job.inhoud)), ("geprint", b""))

    def test_module_kent_de_soort(self) -> None:
        self.assertEqual(printopdracht.CADEAUBON, "Cadeaubon")
