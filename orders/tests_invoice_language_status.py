"""Betaalgedrag hangt af van de betaalrecord, nooit van een vertaald displaylabel."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from typing import Any

from pypdf import PdfReader

from core.test_base import MadeFlowTestCase
from orders.invoice_context import _build_payment_context
from orders.models import Order
from orders.pdf.dispatcher import Layout, generate_invoice_pdf
from orders.tests_invoice_pdf_flow import _make_invoice_context
from payments.models import Payment


class InvoiceLanguageStatusTests(MadeFlowTestCase):
    def _pdf_text(self, layout: Layout, **overrides: Any) -> str:
        context = _make_invoice_context(self.tenant, **overrides)
        pdf = generate_invoice_pdf(context, layout=layout)
        return "".join(page.extract_text() or "" for page in PdfReader(BytesIO(pdf)).pages)

    def test_paid_status_suppresses_instruction_for_any_display_label(self) -> None:
        for layout in ("classic", "flow"):
            for label in ("Betaald", "Paid", "Bezahlt", "Payée", ""):
                with self.subTest(layout=layout, label=label):
                    text = self._pdf_text(
                        layout, payment_is_paid=True, payment_status_display=label
                    )
                    self.assertNotIn("Overmaken", text)
                    self.assertIn("25,00", text)
                    self.assertIn("Croissant", text)
                    if layout == "flow":
                        self.assertIn("Betaald op:", text)

    def test_open_status_keeps_instruction_even_if_label_says_paid(self) -> None:
        for layout in ("classic", "flow"):
            for label in ("Open", "Betaald", "Payée"):
                with self.subTest(layout=layout, label=label):
                    text = self._pdf_text(
                        layout,
                        payment_is_paid=False,
                        payment_status_display=label,
                        paid_at=None,
                    )
                    self.assertIn("Overmaken", text)
                    self.assertIn("25,00", text)
                    if layout == "flow":
                        self.assertNotIn("Betaald op:", text)

    def test_credit_refund_instruction_does_not_depend_on_display_label(self) -> None:
        for layout in ("classic", "flow"):
            for label in ("", "Betaald", "Payée"):
                with self.subTest(layout=layout, label=label):
                    text = self._pdf_text(
                        layout,
                        payment_is_paid=False,
                        payment_status_display=label,
                        is_credit_note=True,
                        credit_for_number="ORIGINAL-1",
                        credit_for_date=date(2026, 2, 1),
                        total_incl_vat="-25.00",
                    )
                    self.assertIn("Dit bedrag storten wij terug op je rekening.", text)
                    self.assertNotIn("Overmaken", text)
                    self.assertIn("-25,00", text)
                    self.assertIn("ORIGINAL-1", text)

    def test_context_boolean_uses_successful_payment_not_payment_method(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=datetime(2026, 11, 6, 10, tzinfo=UTC),
            total=Decimal("25.00"),
            payment_method="mollie",
        )
        payment = Payment.objects.create(
            order=order,
            mollie_payment_id="tr_language_status",
            status="open",
            amount=Decimal("25.00"),
            method="ideal",
        )
        self.assertIs(_build_payment_context([order])["payment_is_paid"], False)
        payment.status = "paid"
        payment.paid_at = datetime(2026, 11, 6, 11, tzinfo=UTC)
        payment.save(update_fields=["status", "paid_at"])
        context = _build_payment_context([order])
        self.assertIs(context["payment_is_paid"], True)
        self.assertEqual(context["payment_status_display"], "Betaald")
        self.assertEqual(context["mollie_payment_id"], payment.mollie_payment_id)
