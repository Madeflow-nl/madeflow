"""Ontvangsten op facturen teruglezen uit Exact: verwijderd of gewijzigd meldt de bakker (30 nov)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from alerts.models import Alert
from orders.models import Invoice, InvoiceReceipt
from orders.services.providers.exact_receipt_readback import ALERT_TYPE
from orders.tests_exact_fixtures import DIVISION
from orders.tests_services_exact_readback import ReadbackBase

RECEIPT_ENTRY = "44444444-aaaa-4bbb-8ccc-000000000001"


class ReceiptReadbackTests(ReadbackBase):
    def setUp(self) -> None:
        super().setUp()
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0412",
            invoice_date=date(2026, 11, 2),
            due_date=date(2026, 11, 2) + timedelta(days=14),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            is_paid=True,
        )
        self.receipt = InvoiceReceipt.objects.create(
            tenant=self.tenant,
            invoice=invoice,
            kind=InvoiceReceipt.KIND_PAYMENT,
            source_ref="tr_1",
            group=InvoiceReceipt.GROUP_MOLLIE,
            amount=Decimal("109.00"),
            money_date=date(2026, 11, 3),
            provider="exact",
        )
        self.receipt.mark_booked(RECEIPT_ENTRY, administration=DIVISION)
        self._exact_has(Decimal("109.00"))

    def _exact_has(self, amount: Decimal) -> None:
        self.exact.books[(self.receipt.entry_number, 2026)] = {
            "id": RECEIPT_ENTRY,
            "lines": [
                {"GLAccount": "tussen", "AmountFC": float(amount), "VATCode": ""},
                {"GLAccount": "debiteuren", "AmountFC": float(-amount), "VATCode": ""},
            ],
        }
        self.exact.touch(RECEIPT_ENTRY)

    def _alerts(self) -> int:
        return Alert.objects.filter(tenant=self.tenant, alert_type=ALERT_TYPE).count()

    def test_eerste_nacht_leest_de_ontvangst_en_bewaart_de_regels(self) -> None:
        result = self._run()

        self.receipt.refresh_from_db()
        self.assertEqual(result.receipts, 1)
        self.assertEqual(self.receipt.readback_state, InvoiceReceipt.READ_OK)
        self.assertEqual(len(self.receipt.readback_line_ids), 2)
        self.assertEqual(self._alerts(), 0)

    def test_tweede_nacht_zonder_wijziging_leest_niets(self) -> None:
        self._run()
        self.assertEqual(self._run().receipts, 0)

    def test_verwijderd_in_exact_meldt_de_bakker_een_keer(self) -> None:
        self._run()
        self.receipt.refresh_from_db()
        del self.exact.books[(self.receipt.entry_number, 2026)]
        self.exact.stamp += 1
        self.exact.deleted.append(
            {
                "Timestamp": str(self.exact.stamp),
                "EntityKey": self.receipt.readback_line_ids[0],
                "EntityType": 1,
            }
        )

        self._run()
        self._run()

        self.receipt.refresh_from_db()
        self.assertEqual(self.receipt.readback_state, InvoiceReceipt.READ_GONE)
        self.assertEqual(self._alerts(), 1)
        alert = Alert.objects.get(alert_type=ALERT_TYPE)
        self.assertIn("verwijderd", alert.title)
        self.assertIn("MF-2026-0412", alert.title)
        # Exact kiest het boekstuknummer; de bakker zoekt op het kenmerk (koude blik 7 dec 2026).
        self.assertIn(f"kenmerk [MFO {self.receipt.entry_number}]", alert.message)
        self.assertNotIn("boekstuk", alert.message)

    def test_gewijzigd_bedrag_in_exact_meldt_de_bakker(self) -> None:
        self._run()
        self._exact_has(Decimal("100.00"))

        self._run()

        self.receipt.refresh_from_db()
        self.assertEqual(self.receipt.readback_state, InvoiceReceipt.READ_CHANGED)
        self.assertIn("gewijzigd", Alert.objects.get(alert_type=ALERT_TYPE).title)

    def test_zonder_leesrecht_is_een_lege_uitkomst_niet_verwijderd(self) -> None:
        self._run()
        self.exact.blind = True
        self.exact.touch(RECEIPT_ENTRY)

        result = self._run()

        self.receipt.refresh_from_db()
        self.assertIn("rechten", result.not_read)
        self.assertEqual(self.receipt.readback_state, InvoiceReceipt.READ_OK)
        self.assertEqual(self._alerts(), 0)

    def test_ontvangst_uit_een_andere_administratie_wordt_niet_gelezen(self) -> None:
        InvoiceReceipt.objects.filter(pk=self.receipt.pk).update(administration="999999")

        self.assertEqual(self._run().receipts, 0)
