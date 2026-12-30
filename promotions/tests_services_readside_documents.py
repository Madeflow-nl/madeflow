"""Kortingsnotitie op verzamelfactuur en creditfactuur (koude blik 17 nov, 2e ronde, punt 5).

Op de gewone factuurtabel legt "Actiekorting CODE: - € x incl. btw" uit waarom stukprijs x
aantal hoger is dan het regeltotaal. De verzamelfactuur (classic en flow) en de creditregels
lieten die notitie weg. Rendertest per variant: tekst uit de echte PDF.
"""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO

from django.utils import timezone
from pypdf import PdfReader

from orders.invoice_context import build_invoice_context
from orders.models import Invoice
from orders.pdf.invoice_reportlab import generate_invoice_pdf_classic
from orders.pdf.invoice_reportlab_v2 import generate_invoice_pdf_flow
from orders.services.credit_note_service import create_credit_note
from orders.services.invoice_service import create_invoice_for_order, create_invoice_for_orders
from pricing.vat import share_of
from promotions.services.readside import credit_promo_fields
from promotions.tests_services_readside_discount import DiscountReadSideOpzet


def _pdf_text(pdf: bytes) -> str:
    return " ".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)


class DiscountNoteOnDocumentsTests(DiscountReadSideOpzet):
    def _render_both(self, invoice: Invoice) -> dict[str, str]:
        context = build_invoice_context(invoice)
        return {
            "classic": _pdf_text(generate_invoice_pdf_classic(context)),
            "flow": _pdf_text(generate_invoice_pdf_flow(context)),
        }

    def test_collective_invoice_shows_the_note(self) -> None:
        tweede = self._bestel("EURO", "mollie", "bob@example.com")
        invoice = create_invoice_for_orders([self.order, tweede], self.tenant)
        self.assertTrue(build_invoice_context(invoice)["is_multi_order"])
        for variant, text in self._render_both(invoice).items():
            with self.subTest(variant=variant):
                self.assertGreaterEqual(text.count("Actiekorting EURO"), 2, text)

    def test_credit_lines_carry_the_credited_discount_share(self) -> None:
        invoice = create_invoice_for_order(self.order, self.tenant)
        Invoice.objects.filter(pk=invoice.pk).update(sent_at=timezone.now())
        invoice.refresh_from_db()
        idx = next(
            i for i, it in enumerate(invoice.line_items) if it["product_id"] == self.brood.pk
        )
        share = Decimal(invoice.line_items[idx]["promo_discount"])  # 3 broden
        part = create_credit_note(invoice, [{"line_index": idx, "new_quantity": 2}])
        (line,) = part.line_items
        self.assertEqual(line["promo_code"], "EURO")
        first = Decimal(line["promo_discount"])
        self.assertEqual(first, share_of(share, 1, 3))
        for variant, text in self._render_both(part).items():
            with self.subTest(variant=variant):
                self.assertIn("Actiekorting EURO", text)
        rest = create_credit_note(invoice, [{"line_index": idx, "new_quantity": 1}])  # nog 2 terug
        self.assertEqual(first + Decimal(rest.line_items[0]["promo_discount"]), share)

    def test_credit_promo_fields_edges(self) -> None:
        item = {"promo_code": "EURO", "promo_discount": "1.00"}
        self.assertEqual(credit_promo_fields(item, 1, 3)["promo_discount"], "0.33")
        self.assertEqual(credit_promo_fields(item, 2, 3, already=1)["promo_discount"], "0.67")
        self.assertEqual(credit_promo_fields(item, 3, 3)["promo_discount"], "1.00")
        self.assertEqual(credit_promo_fields({"line_total": "1.00"}, 1, 3), {})
        self.assertEqual(credit_promo_fields({**item, "promo_discount": "x"}, 1, 3), {})
