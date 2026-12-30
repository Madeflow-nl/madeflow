"""Kassabetalingen op een factuur worden ontvangsten, elk met een eigen kenmerk."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from orders.models import InvoiceReceipt
from orders.services.invoice_receipts import (
    kassa_candidates,
    record_kassa_receipts,
    record_receipts,
)
from orders.services.invoice_service import create_invoice_for_order
from orders.tests_services_kopiebon import KopiebonBase
from payments.models import Payment


class KassaOntvangstTests(KopiebonBase):
    def setUp(self) -> None:
        super().setUp()
        self.invoice = create_invoice_for_order(
            self._order(betaalwijze="on_account", betaald=False), tenant=self.tenant
        )

    def _kassa(self, methode: str, bedrag: str) -> Payment:
        return Payment.objects.create(
            invoice=self.invoice,
            method=methode,
            amount=Decimal(bedrag),
            status="paid",
            paid_at=timezone.now(),
            metadata={"bron": "kassa_factuur"},
        )

    def test_kandidaten_per_betaling_met_eigen_kenmerk(self) -> None:
        contant = self._kassa("contant", "5.00")
        pin = self._kassa("pin", "2.63")

        self.assertEqual(
            [(c.ref, c.group, c.amount) for c in kassa_candidates(self.invoice)],
            [
                (f"kassa-{contant.pk}", "contant", Decimal("5.00")),
                (f"kassa-{pin.pk}", "pin", Decimal("2.63")),
            ],
        )

    def test_andere_betalingen_op_de_factuur_tellen_niet(self) -> None:
        Payment.objects.create(
            invoice=self.invoice, method="contant", amount=Decimal("1"), status="paid"
        )
        self.assertEqual(kassa_candidates(self.invoice), [])

    def test_pas_vastleggen_als_de_factuur_betaald_is(self) -> None:
        self._kassa("contant", "7.63")
        self.assertEqual(record_receipts(self.invoice, "exact"), [])

        self.invoice.is_paid = True
        self.invoice.save(update_fields=["is_paid"])
        record_receipts(self.invoice, "exact")
        record_kassa_receipts(self.invoice, "exact")

        self.assertEqual(
            list(InvoiceReceipt.objects.values_list("group", "amount")),
            [("contant", Decimal("7.63"))],
        )
