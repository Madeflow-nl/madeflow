"""Factuur-PDF wordt opgemaakt onder de opgeslagen documenttaal (COMMIT_65).

Nieuwe render activeert precies `Invoice.language` en herstelt de vorige taal altijd, ook
na een fout. Een opgeslagen PDF blijft hetzelfde bestand. Bedragen zijn in elke taal gelijk.
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.utils import timezone, translation
from pypdf import PdfReader

from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, OrderLine
from orders.services.invoice_email import _ensure_pdf
from orders.services.invoice_pdf_render import documenttaal, render_invoice_pdf
from orders.services.invoice_service import create_invoice_for_order
from products.models import Product


class InvoiceRenderLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", vat_category=self.vat_laag
        )

    def invoice(self, language: str) -> Invoice:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            pickup_date=date(2026, 3, 10),
            total=Decimal("10.00"),
            billing_name=self.customer.name,
            billing_email="klant@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
            language=language,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            tax_rate=Decimal("0.0900"),
        )
        return create_invoice_for_order(order, self.tenant)

    def test_each_render_uses_its_own_language_and_restores_the_active_one(self) -> None:
        seen: list[tuple[str, Any]] = []

        def opname(context: dict[str, Any]) -> bytes:
            seen.append((translation.get_language(), context["document_language"]))
            return b"%PDF-"

        with (
            translation.override("nl"),
            patch("orders.pdf.invoice_reportlab.generate_invoice_pdf", side_effect=opname),
        ):
            for language in ("fr", "de", "nl"):
                render_invoice_pdf(self.invoice(language))
                self.assertEqual(translation.get_language(), "nl")
        self.assertEqual(seen, [("fr", "fr"), ("de", "de"), ("nl", "nl")])

    def test_exception_during_render_never_leaks_the_document_language(self) -> None:
        invoice = self.invoice("fr")
        with (
            translation.override("de"),
            patch(
                "orders.pdf.invoice_reportlab.generate_invoice_pdf",
                side_effect=RuntimeError("kapot"),
            ),
        ):
            with self.assertRaises(RuntimeError):
                render_invoice_pdf(invoice)
            self.assertEqual(translation.get_language(), "de")
        with translation.override("en"), documenttaal(invoice) as taal:
            self.assertEqual((taal, translation.get_language()), ("fr", "fr"))

    def test_real_pdf_amounts_are_identical_in_every_language(self) -> None:
        def tekst(language: str) -> str:
            pdf = render_invoice_pdf(self.invoice(language))
            self.assertTrue(pdf.startswith(b"%PDF"))
            return "".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)

        nl, fr = tekst("nl"), tekst("fr")
        for bedrag in ("10,00", "0,83"):
            with self.subTest(bedrag=bedrag):
                self.assertIn(bedrag, nl)
                self.assertIn(bedrag, fr)
        self.assertIn("Pain aux céréales", fr)

    def test_stored_pdf_stays_the_same_file(self) -> None:
        invoice = self.invoice("fr")
        invoice.pdf_file.save("bestaand.pdf", ContentFile(b"%PDF-origineel"), save=False)
        invoice.pdf_generated_at = timezone.now()
        invoice.save(update_fields=["pdf_file", "pdf_generated_at"])
        before = hashlib.sha256(invoice.pdf_file.read()).hexdigest()
        invoice.pdf_file.close()
        with patch("orders.services.invoice_pdf_render.render_invoice_pdf") as render:
            _ensure_pdf(invoice)
        render.assert_not_called()
        invoice.refresh_from_db()
        self.assertEqual(hashlib.sha256(invoice.pdf_file.read()).hexdigest(), before)
