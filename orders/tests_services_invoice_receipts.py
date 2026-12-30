"""Tests: ontvangsten op facturen vastleggen, één rij per geldgebeurtenis (COMMIT_12a)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Invoice, InvoiceReceipt
from orders.models.invoice_receipt import RECEIPT_NUMBER_BASE, InvoiceReceiptChanged
from orders.services.accounting_payment_sync import (
    PaidCandidate,
    bitcoin_candidates,
    mollie_candidates,
)
from orders.services.invoice_receipts import (
    ReceiptUnclear,
    open_payments,
    record_chargeback,
    record_receipts,
)
from payments.models import Payment, Refund

PAID_AT = datetime(2026, 11, 3, 23, 30, tzinfo=ZoneInfo("UTC"))  # 4 nov in Amsterdam


class InvoiceReceiptTests(FrozenTimeMixin, TwoTenantTestCase):
    def _invoice(self, tenant=None, number: str = "MF-2026-0001", **extra) -> Invoice:  # type: ignore[no-untyped-def]
        fields = {
            "tenant": tenant or self.tenant,
            "invoice_number": number,
            "invoice_date": date(2026, 11, 2),
            "due_date": date(2026, 11, 2) + timedelta(days=14),
            "total_excl_vat": Decimal("100.00"),
            "total_vat": Decimal("9.00"),
            "total_incl_vat": Decimal("109.00"),
            "is_paid": True,
            "paid_at": PAID_AT,
        }
        fields.update(extra)
        return Invoice.objects.create(**fields)

    def _incasso(self, invoice: Invoice, ref: str, paid_at: datetime = PAID_AT) -> Payment:
        return Payment.objects.create(
            invoice=invoice,
            amount=invoice.total_incl_vat,
            status="paid",
            paid_at=paid_at,
            mollie_payment_id=ref,
        )

    def test_betaling_wordt_een_rij_met_bedrag_datum_en_kenmerk(self) -> None:
        invoice = self._invoice()
        self._incasso(invoice, "tr_1")

        rows = record_receipts(invoice, "exact")

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.kind, InvoiceReceipt.KIND_PAYMENT)
        self.assertEqual(row.source_ref, "tr_1")
        self.assertEqual(row.group, InvoiceReceipt.GROUP_MOLLIE)
        self.assertEqual(row.amount, Decimal("109.00"))
        self.assertEqual(row.money_date, date(2026, 11, 4))
        self.assertEqual(row.provider, "exact")
        self.assertEqual(row.tenant_id, self.tenant.pk)
        self.assertEqual(row.entry_number, RECEIPT_NUMBER_BASE + row.pk)

    def test_tweede_keer_vastleggen_geeft_niets_dubbel(self) -> None:
        invoice = self._invoice()
        self._incasso(invoice, "tr_1")
        record_receipts(invoice, "exact")

        self.assertEqual(record_receipts(invoice, "exact"), [])
        self.assertEqual(InvoiceReceipt.objects.count(), 1)

    def test_bitcoin_gaat_voor_mollie(self) -> None:
        invoice = self._invoice()
        Payment.objects.create(
            invoice=invoice,
            amount=invoice.total_incl_vat,
            status="paid",
            method="bitcoin",
            btcpay_invoice_id="btc-1",
        )

        (row,) = record_receipts(invoice, "exact")

        self.assertEqual((row.group, row.source_ref), (InvoiceReceipt.GROUP_BITCOIN, "btc-1"))

    def test_zonder_kenmerk_of_onbetaald_niets(self) -> None:
        self.assertEqual(record_receipts(self._invoice(), "exact"), [])
        unpaid = self._invoice(number="MF-2026-0002", is_paid=False, paid_at=None)
        self.assertEqual(record_receipts(unpaid, "exact"), [])
        self.assertFalse(InvoiceReceipt.objects.exists())

    def test_storno_zet_een_tegenrij_met_omgekeerd_teken(self) -> None:
        invoice = self._invoice()
        self._incasso(invoice, "tr_1")
        record_receipts(invoice, "exact")

        (row,) = record_chargeback(invoice)

        self.assertEqual(row.kind, InvoiceReceipt.KIND_CHARGEBACK)
        self.assertEqual((row.source_ref, row.amount), ("tr_1", Decimal("-109.00")))
        self.assertEqual(open_payments(invoice), [])
        self.assertEqual(record_chargeback(invoice), [], "een tweede storno-webhook: niets")

    def test_storno_zonder_vastgelegde_betaling_legt_niets_vast(self) -> None:
        invoice = self._invoice()
        self._incasso(invoice, "tr_1")

        self.assertEqual(record_chargeback(invoice), [])

    def test_opnieuw_betaald_na_storno_wordt_een_nieuwe_betaling(self) -> None:
        invoice = self._invoice()
        self._incasso(invoice, "tr_1")
        record_receipts(invoice, "exact")
        record_chargeback(invoice)
        # De gestorneerde incasso blijft bij ons op "paid"; de nieuwe is later betaald.
        self._incasso(invoice, "tr_2", paid_at=PAID_AT + timedelta(days=9))

        (row,) = record_receipts(invoice, "exact")

        self.assertEqual((row.kind, row.source_ref), (InvoiceReceipt.KIND_PAYMENT, "tr_2"))
        self.assertEqual(InvoiceReceipt.objects.filter(invoice=invoice).count(), 3)

    def test_betaald_met_een_al_gestorneerd_kenmerk_is_onduidelijk(self) -> None:
        invoice = self._invoice()
        self._incasso(invoice, "tr_1")
        record_receipts(invoice, "exact")
        record_chargeback(invoice)

        with self.assertRaises(ReceiptUnclear):
            record_receipts(invoice, "exact")

    def test_terugbetaling_op_een_creditnota_per_refund_negatief(self) -> None:
        original = self._invoice()
        payment = self._incasso(original, "tr_1")
        credit = self._invoice(
            number="CN-2026-0001",
            is_credit_note=True,
            is_paid=False,
            paid_at=None,
            refunded_at=PAID_AT,
        )
        for ref, amount in (("re_1", "10.00"), ("re_2", "5.45")):
            Refund.objects.create(
                payment=payment,
                credit_note=credit,
                amount=Decimal(amount),
                status=Refund.STATUS_REFUNDED,
                mollie_refund_id=ref,
            )
        Refund.objects.create(
            payment=payment, credit_note=credit, amount=Decimal("1.00"), status="pending"
        )

        rows = record_receipts(credit, "exact")

        self.assertEqual(
            [(r.kind, r.source_ref, r.amount) for r in rows],
            [
                (InvoiceReceipt.KIND_REFUND, "re_1", Decimal("-10.00")),
                (InvoiceReceipt.KIND_REFUND, "re_2", Decimal("-5.45")),
            ],
        )
        self.assertEqual(record_receipts(credit, "exact"), [])

    def test_betaallink_na_storno_wordt_de_nieuwe_betaling(self) -> None:
        """Punt 3: de gestorneerde incasso blijft bij ons op "paid"; de betaallink wint."""
        invoice = self._invoice(mollie_payment_link_id="pl_1")
        self._incasso(invoice, "tr_1")
        record_receipts(invoice, "exact")
        record_chargeback(invoice)
        later = PAID_AT + timedelta(days=12)
        link = [PaidCandidate("tr_link", "mollie", Decimal("109.00"), later)]

        with patch("orders.services.accounting_payment_sync._link_candidates", return_value=link):
            (row,) = record_receipts(invoice, "exact")

        self.assertEqual((row.source_ref, row.money_date), ("tr_link", date(2026, 11, 16)))

    def test_het_werkelijk_betaalde_bedrag_telt_niet_het_factuurtotaal(self) -> None:
        """Punt 4: een betaling van minder dan het totaal boekt wat er binnenkwam."""
        invoice = self._invoice()
        Payment.objects.create(
            invoice=invoice,
            amount=Decimal("50.00"),
            status="paid",
            paid_at=PAID_AT,
            mollie_payment_id="tr_deel",
        )

        (row,) = record_receipts(invoice, "exact")

        self.assertEqual(row.amount, Decimal("50.00"))

    def test_mollie_kandidaten_nieuwste_incasso_eerst_en_zonder_skip(self) -> None:
        invoice = self._invoice()
        self._incasso(invoice, "tr_oud")
        self._incasso(invoice, "tr_nieuw", paid_at=PAID_AT + timedelta(days=1))

        self.assertEqual([c.ref for c in mollie_candidates(invoice)], ["tr_nieuw", "tr_oud"])
        self.assertEqual(
            [c.ref for c in mollie_candidates(invoice, skip=frozenset({"tr_nieuw"}))], ["tr_oud"]
        )
        self.assertEqual(mollie_candidates(invoice)[0].amount, Decimal("109.00"))

    def test_bitcoin_kandidaten_alleen_betaald_en_van_deze_factuur(self) -> None:
        invoice = self._invoice()
        other = self._invoice(tenant=self.other_tenant)
        for inv, ref, status in (
            (invoice, "btc-1", "paid"),
            (invoice, "btc-2", "pending"),
            (other, "btc-9", "paid"),
        ):
            Payment.objects.create(
                invoice=inv, amount=Decimal("1.00"), status=status, method="bitcoin",
                btcpay_invoice_id=ref,
            )  # fmt: skip

        self.assertEqual([c.ref for c in bitcoin_candidates(invoice)], ["btc-1"])

    def test_bedrag_van_een_vastgelegde_ontvangst_wijzigt_nooit(self) -> None:
        invoice = self._invoice()
        self._incasso(invoice, "tr_1")
        (row,) = record_receipts(invoice, "exact")

        row.amount = Decimal("1.00")
        with self.assertRaises(InvoiceReceiptChanged):
            row.save()

        row.refresh_from_db()
        row.mark_booked("entry-guid")
        row.refresh_from_db()
        self.assertEqual((row.external_id, row.amount), ("entry-guid", Decimal("109.00")))
        self.assertIsNotNone(row.booked_at)

    def test_rij_hoort_bij_de_bakkerij_van_de_factuur(self) -> None:
        mine = self._invoice()
        theirs = self._invoice(tenant=self.other_tenant)
        self._incasso(mine, "tr_1")
        self._incasso(theirs, "tr_9")

        record_receipts(mine, "exact")
        record_receipts(theirs, "exact")

        self.assertEqual(
            list(
                InvoiceReceipt.objects.for_tenant(self.tenant).values_list("source_ref", flat=True)
            ),
            ["tr_1"],
        )
        self.assertEqual(
            InvoiceReceipt.objects.get(source_ref="tr_9").tenant_id, self.other_tenant.pk
        )
