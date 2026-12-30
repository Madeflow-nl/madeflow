"""Factuur betalen aan de kassa: betaling op de factuur, kastelling en ontvangst in het pakket."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from django.test import override_settings
from django.utils import timezone

from kassa.models_kaslade import Kaslade
from kassa.services.factuur_betalen import (
    FactuurBetalenFout,
    betaal_factuur,
    zoek_open_facturen,
)
from kassa.services.kastelling import systeem_kasgeld
from orders.models import AccountingConfig, Invoice, InvoiceReceipt
from orders.services.invoice_receipts import kassa_candidates, record_kassa_receipts
from orders.services.invoice_service import create_invoice_for_order
from orders.tests_services_kopiebon import KopiebonBase


class FactuurBetalenBase(KopiebonBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.factuur_betalen_aan = True
        self.tenant.save(update_fields=["factuur_betalen_aan"])
        self.invoice = create_invoice_for_order(
            self._order(betaalwijze="on_account", betaald=False), tenant=self.tenant
        )

    def _betaal(self, methode: str = "contant", bedrag: str | None = None, **kw: object) -> Invoice:
        return betaal_factuur(
            tenant=self.tenant,
            invoice_id=self.invoice.pk,
            methode=methode,
            bedrag=Decimal(bedrag) if bedrag else None,
            idempotency_key=str(kw.pop("key", uuid4())),
            **kw,
        )


class ZoekenTests(FactuurBetalenBase):
    def test_vindt_open_factuur_op_nummer_en_naam(self) -> None:
        op_nummer = zoek_open_facturen(self.tenant, self.invoice.invoice_number)
        op_naam = zoek_open_facturen(self.tenant, "test klant")

        self.assertEqual([f.id for f in op_nummer], [self.invoice.pk])
        self.assertEqual([f.id for f in op_naam], [self.invoice.pk])
        self.assertEqual(op_naam[0].te_betalen, Decimal("7.63"))

    def test_kopiebon_en_betaalde_factuur_staan_er_niet_in(self) -> None:
        create_invoice_for_order(self._order(), tenant=self.tenant)  # kopiebon
        self._betaal()

        self.assertEqual(zoek_open_facturen(self.tenant, "test klant"), [])


class BetalenTests(FactuurBetalenBase):
    def test_contant_in_een_keer_zet_de_factuur_op_betaald(self) -> None:
        invoice = self._betaal()

        self.assertTrue(invoice.is_paid)
        payment = invoice.payments.get()
        self.assertEqual((payment.method, payment.amount), ("contant", Decimal("7.63")))

    def test_in_delen_pas_voldaan_na_het_laatste_deel(self) -> None:
        self.assertFalse(self._betaal(bedrag="5.00").is_paid)
        self.assertTrue(self._betaal("pin").is_paid)
        self.assertEqual(
            sorted(p.amount for p in self.invoice.payments.all()),
            [Decimal("2.63"), Decimal("5.00")],
        )

    def test_meer_dan_open_wordt_geweigerd(self) -> None:
        with self.assertRaises(FactuurBetalenFout):
            self._betaal(bedrag="8.00")

    def test_dubbel_tikken_betaalt_een_keer(self) -> None:
        key = uuid4()
        self._betaal(bedrag="2.00", key=key)
        self._betaal(bedrag="2.00", key=key)

        self.assertEqual(self.invoice.payments.count(), 1)

    def test_contant_telt_mee_in_de_kassalade_van_het_toestel(self) -> None:
        la = Kaslade.objects.create(tenant=self.tenant, naam="Achter")
        toestel = SimpleNamespace(kaslade=la, tenant_id=self.tenant.pk)
        nu = timezone.now() + timedelta(seconds=1)

        self._betaal(toestel=toestel)

        self.assertEqual(systeem_kasgeld(self.tenant, None, nu, kaslade=la), Decimal("7.63"))
        self.assertEqual(kassa_candidates(self.invoice)[0].group, f"contant@{la.pk}")

    # De rem staat in de toekomst, anders hangt de test aan de echte datum (rood vanaf 22 dec 2026).
    @override_settings(SNELSTART_BEVROREN_TOT=date(2999, 1, 1))
    def test_snelstart_kan_pas_na_de_meting(self) -> None:
        AccountingConfig.objects.create(tenant=self.tenant, provider="snelstart")

        with self.assertRaises(FactuurBetalenFout):
            self._betaal()


class OntvangstTests(FactuurBetalenBase):
    def test_elke_kassabetaling_een_ontvangst_een_keer(self) -> None:
        self._betaal(bedrag="5.00")
        self._betaal("pin")

        record_kassa_receipts(self.invoice, "exact")
        record_kassa_receipts(self.invoice, "exact")

        rows = InvoiceReceipt.objects.filter(invoice=self.invoice).order_by("pk")
        self.assertEqual(
            [(r.group, r.amount) for r in rows],
            [("contant", Decimal("5.00")), ("pin", Decimal("2.63"))],
        )

    def test_schakelaar_uit_weigert(self) -> None:
        self.tenant.factuur_betalen_aan = False
        self.tenant.save(update_fields=["factuur_betalen_aan"])

        with self.assertRaises(FactuurBetalenFout):
            self._betaal()
