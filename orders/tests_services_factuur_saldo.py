"""Wat er op een factuur al betaald is en wat er nog openstaat."""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.invoice_context import build_invoice_context
from orders.models import Invoice, Order
from orders.pdf.dispatcher import generate_invoice_pdf
from orders.services.factuur_saldo import factuur_saldo
from orders.services.invoice_email import _mail_saldo
from orders.services.invoice_service import create_invoice_for_order
from orders.tests_invoice_golden import GOLDEN_FACTUURTOTAAL, InvoiceGoldenFixtureMixin
from payments.models import Payment, Refund


class FactuurSaldoTests(MadeFlowTestCase):
    def _factuur(self, *betaald: str, totaal: str = "20.00") -> Invoice:
        vandaag = timezone.localdate()
        factuur = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=f"F-{Invoice.objects.count() + 1}",
            invoice_date=vandaag,
            due_date=vandaag,
            total_excl_vat=Decimal(totaal),
            total_vat=Decimal("0"),
            total_incl_vat=Decimal(totaal),
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal(totaal),
            payment_method="on_account",
            invoice=factuur,
        )
        for bedrag in betaald:
            Payment.objects.create(
                order=order, method="contant", amount=Decimal(bedrag), status="paid"
            )
        return factuur

    def test_niets_betaald_alles_open(self) -> None:
        saldo = factuur_saldo(self._factuur())
        self.assertEqual((saldo.al_betaald, saldo.te_betalen), (Decimal("0"), Decimal("20.00")))
        self.assertFalse(saldo.deels_betaald)

    def test_deels_betaald_aan_de_balie(self) -> None:
        saldo = factuur_saldo(self._factuur("5.00", "2.50"))
        self.assertEqual((saldo.al_betaald, saldo.te_betalen), (Decimal("7.50"), Decimal("12.50")))
        self.assertTrue(saldo.deels_betaald)

    def test_een_teruggave_telt_niet_als_betaald(self) -> None:
        factuur = self._factuur("5.00")
        Refund.objects.create(
            payment=Payment.objects.get(),
            amount=Decimal("5.00"),
            status=Refund.STATUS_REFUNDED,
            metadata={"method": "contant"},
        )
        self.assertEqual(factuur_saldo(factuur).te_betalen, Decimal("20.00"))

    def test_op_betaald_gezet_heeft_niets_open(self) -> None:
        factuur = self._factuur("5.00")
        factuur.is_paid = True
        self.assertEqual(factuur_saldo(factuur).te_betalen, Decimal("0"))


class DeelsBetaaldeFactuurTests(InvoiceGoldenFixtureMixin, TestCase):
    """Een betaling van minder dan het factuurbedrag maakt de factuur niet betaald."""

    def _factuur(self, bedrag: Decimal) -> Invoice:
        self._setup_golden_fixtures()
        Payment.objects.all().delete()
        Payment.objects.create(order=self.order, method="contant", amount=bedrag, status="paid")
        return create_invoice_for_order(self.order, tenant=self.tenant)

    def test_pdf_en_mail_tonen_het_betaalde_deel_en_de_rest(self) -> None:
        factuur = self._factuur(Decimal("5.00"))
        ctx = build_invoice_context(factuur)

        rest = f"{GOLDEN_FACTUURTOTAAL - Decimal('5.00'):.2f}"
        self.assertFalse(ctx["payment_is_paid"])
        self.assertEqual((ctx["al_betaald"], ctx["te_betalen"]), ("5.00", rest))
        self.assertEqual(_mail_saldo(factuur), {"al_betaald": "5.00", "te_betalen": rest})
        self.assertGreater(len(generate_invoice_pdf(ctx)), 1000)

    def test_helemaal_betaald_blijft_betaald(self) -> None:
        ctx = build_invoice_context(self._factuur(GOLDEN_FACTUURTOTAAL))

        self.assertTrue(ctx["payment_is_paid"])
        self.assertNotIn("te_betalen", ctx)
