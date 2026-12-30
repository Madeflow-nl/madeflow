"""Tests for credit note PDF generation, list display, and detail rendering."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.invoice_context import build_invoice_context
from orders.models import Invoice


class CreditNotePdfContextTest(MadeFlowTestCase):
    """Tests for build_invoice_context with credit notes."""

    def setUp(self) -> None:
        super().setUp()
        # build_invoice_context vereist tenant bedrijfsgegevens
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save(update_fields=["kvk_number", "btw_number", "iban"])
        self.original = self._create_invoice(
            invoice_number="MF-2026-0001",
            sent_at=timezone.now(),
        )
        self.credit_note = self._create_credit_note(self.original)

    def _create_invoice(self, **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": "MF-2026-0099",
            "tenant": self.tenant,
            "invoice_date": date.today(),
            "due_date": date.today() + timedelta(days=14),
            "total_excl_vat": Decimal("50.00"),
            "total_vat": Decimal("4.50"),
            "total_incl_vat": Decimal("54.50"),
            "line_items": [
                {
                    "product_name": "Brood",
                    "quantity": 5,
                    "unit_price": "5.00",
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                },
            ],
            "vat_breakdown": [
                {"rate": "0.0900", "rate_display": "9%", "base": "25.00", "amount": "2.25"}
            ],
            "recipient_snapshot": {
                "company": "Test Bakkerij",
                "person": "Test Klant",
                "email": "test@example.com",
                "phone": "",
                "address_lines": ["Teststraat 1", "1234 AB Teststad"],
                "vat_id": "",
                "kvk_number": "",
            },
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _create_credit_note(self, original: Invoice) -> Invoice:
        return Invoice.objects.create(
            invoice_number="CN-2026-0001",
            tenant=self.tenant,
            invoice_date=date.today(),
            due_date=date.today(),
            is_credit_note=True,
            credit_for=original,
            correction_reason="2 broden te veel",
            total_excl_vat=Decimal("-10.00"),
            total_vat=Decimal("-0.90"),
            total_incl_vat=Decimal("-10.90"),
            line_items=[
                {
                    "product_name": "Brood",
                    "quantity": -2,
                    "unit_price": "5.00",
                    "tax_rate": "0.0900",
                    "line_total": "-10.00",
                    "line_tax": "-0.90",
                    "is_shipping": False,
                },
            ],
            vat_breakdown=[
                {"rate": "0.0900", "rate_display": "9%", "base": "-10.00", "amount": "-0.90"}
            ],
            recipient_snapshot=original.recipient_snapshot,
        )

    def test_credit_note_context_has_credit_fields(self) -> None:
        """Credit note context bevat is_credit_note, credit_for_number, correction_reason."""
        ctx = build_invoice_context(self.credit_note)
        self.assertTrue(ctx["is_credit_note"])
        self.assertEqual(ctx["credit_for_number"], self.original.invoice_number)
        self.assertEqual(ctx["credit_for_date"], self.original.invoice_date)
        self.assertEqual(ctx["correction_reason"], "2 broden te veel")

    def test_credit_note_context_no_orders_required(self) -> None:
        """Credit notes mogen geen gekoppelde orders hebben."""
        ctx = build_invoice_context(self.credit_note)
        self.assertEqual(ctx["order_numbers"], [])

    def test_credit_note_context_negative_amounts(self) -> None:
        """Negatieve bedragen worden correct doorgegeven."""
        ctx = build_invoice_context(self.credit_note)
        self.assertEqual(ctx["total_incl_vat"], "-10.90")

    def test_regular_invoice_context_unchanged(self) -> None:
        """Reguliere factuur context bevat is_credit_note=False."""
        from orders.models import Order

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("54.50"),
            invoice=self.original,
        )
        ctx = build_invoice_context(self.original)
        self.assertFalse(ctx["is_credit_note"])
        self.assertEqual(ctx["credit_for_number"], "")
        self.assertIsNone(ctx["credit_for_date"])
        self.assertIn(order.order_number, ctx["order_numbers"])


class CreditNotePdfGenerationTest(MadeFlowTestCase):
    """Tests for PDF generation of credit notes."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save(update_fields=["kvk_number", "btw_number", "iban"])
        self.original = Invoice.objects.create(
            invoice_number="MF-2026-0001",
            tenant=self.tenant,
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("4.50"),
            total_incl_vat=Decimal("54.50"),
            sent_at=timezone.now(),
            line_items=[
                {
                    "product_name": "Brood",
                    "quantity": 5,
                    "unit_price": "5.00",
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                },
            ],
            vat_breakdown=[
                {"rate": "0.0900", "rate_display": "9%", "base": "25.00", "amount": "2.25"}
            ],
            recipient_snapshot={
                "company": "Test Bakkerij",
                "person": "Test Klant",
                "email": "test@example.com",
                "phone": "",
                "address_lines": ["Teststraat 1"],
                "vat_id": "",
                "kvk_number": "",
            },
        )

    def test_credit_note_pdf_bytes(self) -> None:
        """Credit note PDF kan gegenereerd worden."""
        from orders.pdf.invoice_reportlab import generate_invoice_pdf

        credit_note = Invoice.objects.create(
            invoice_number="CN-2026-0001",
            tenant=self.tenant,
            invoice_date=date.today(),
            due_date=date.today(),
            is_credit_note=True,
            credit_for=self.original,
            correction_reason="Test reden",
            total_excl_vat=Decimal("-10.00"),
            total_vat=Decimal("-0.90"),
            total_incl_vat=Decimal("-10.90"),
            line_items=[
                {
                    "product_name": "Brood",
                    "quantity": -2,
                    "unit_price": "5.00",
                    "tax_rate": "0.0900",
                    "line_total": "-10.00",
                    "line_tax": "-0.90",
                    "is_shipping": False,
                },
            ],
            vat_breakdown=[
                {"rate": "0.0900", "rate_display": "9%", "base": "-10.00", "amount": "-0.90"}
            ],
            recipient_snapshot=self.original.recipient_snapshot,
        )

        ctx = build_invoice_context(credit_note)
        pdf_bytes = generate_invoice_pdf(ctx)
        self.assertIsInstance(pdf_bytes, bytes)
        self.assertTrue(len(pdf_bytes) > 100)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))


class CreditNoteListApiTest(MadeFlowTestCase):
    """Tests for is_credit_note in API responses."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        self.original = Invoice.objects.create(
            invoice_number="MF-2026-0001",
            tenant=self.tenant,
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("4.50"),
            total_incl_vat=Decimal("54.50"),
            sent_at=timezone.now(),
            line_items=[
                {
                    "product_name": "X",
                    "quantity": 1,
                    "unit_price": "50.00",
                    "tax_rate": "0.09",
                    "line_total": "50.00",
                    "line_tax": "4.50",
                    "is_shipping": False,
                }
            ],
            vat_breakdown=[
                {"rate": "0.09", "rate_display": "9%", "base": "50.00", "amount": "4.50"}
            ],
            recipient_snapshot={
                "company": "",
                "person": "Test",
                "email": "t@t.com",
                "phone": "",
                "address_lines": [],
                "vat_id": "",
                "kvk_number": "",
            },
        )
        self.credit_note = Invoice.objects.create(
            invoice_number="CN-2026-0001",
            tenant=self.tenant,
            invoice_date=date.today(),
            due_date=date.today(),
            is_credit_note=True,
            credit_for=self.original,
            correction_reason="Test",
            total_excl_vat=Decimal("-10.00"),
            total_vat=Decimal("-0.90"),
            total_incl_vat=Decimal("-10.90"),
            line_items=[
                {
                    "product_name": "X",
                    "quantity": -1,
                    "unit_price": "10.00",
                    "tax_rate": "0.09",
                    "line_total": "-10.00",
                    "line_tax": "-0.90",
                    "is_shipping": False,
                }
            ],
            vat_breakdown=[
                {"rate": "0.09", "rate_display": "9%", "base": "-10.00", "amount": "-0.90"}
            ],
            recipient_snapshot=self.original.recipient_snapshot,
        )

    def test_list_api_includes_is_credit_note(self) -> None:
        """List API geeft is_credit_note per factuur."""
        resp = self.client.get(reverse("orders:invoice_list_api"))
        data = resp.json()
        items_by_id = {item["id"]: item for item in data["items"]}
        self.assertFalse(items_by_id[self.original.pk]["is_credit_note"])
        self.assertTrue(items_by_id[self.credit_note.pk]["is_credit_note"])

    def test_detail_api_includes_credit_fields(self) -> None:
        """Detail API geeft credit_for_number en correction_reason."""
        url = reverse("orders:invoice_detail_api", args=[self.credit_note.pk])
        resp = self.client.get(url)
        data = resp.json()
        self.assertTrue(data["is_credit_note"])
        self.assertEqual(data["credit_for_number"], "MF-2026-0001")
        self.assertEqual(data["correction_reason"], "Test")

    def test_detail_api_regular_invoice_no_credit_fields(self) -> None:
        """Detail API voor reguliere factuur heeft lege credit velden."""
        url = reverse("orders:invoice_detail_api", args=[self.original.pk])
        resp = self.client.get(url)
        data = resp.json()
        self.assertFalse(data["is_credit_note"])
        self.assertEqual(data["credit_for_number"], "")


class CreditNoteDetailViewTest(MadeFlowTestCase):
    """Tests for credit note detail page."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        self.original = Invoice.objects.create(
            invoice_number="MF-2026-0001",
            tenant=self.tenant,
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("4.50"),
            total_incl_vat=Decimal("54.50"),
            sent_at=timezone.now(),
            line_items=[
                {
                    "product_name": "X",
                    "quantity": 1,
                    "unit_price": "50.00",
                    "tax_rate": "0.09",
                    "line_total": "50.00",
                    "line_tax": "4.50",
                    "is_shipping": False,
                }
            ],
            vat_breakdown=[
                {"rate": "0.09", "rate_display": "9%", "base": "50.00", "amount": "4.50"}
            ],
            recipient_snapshot={
                "company": "",
                "person": "Test",
                "email": "t@t.com",
                "phone": "",
                "address_lines": [],
                "vat_id": "",
                "kvk_number": "",
            },
        )
        self.credit_note = Invoice.objects.create(
            invoice_number="CN-2026-0001",
            tenant=self.tenant,
            invoice_date=date.today(),
            due_date=date.today(),
            is_credit_note=True,
            credit_for=self.original,
            correction_reason="2 broden niet geleverd",
            total_excl_vat=Decimal("-10.00"),
            total_vat=Decimal("-0.90"),
            total_incl_vat=Decimal("-10.90"),
            line_items=[
                {
                    "product_name": "X",
                    "quantity": -1,
                    "unit_price": "10.00",
                    "tax_rate": "0.09",
                    "line_total": "-10.00",
                    "line_tax": "-0.90",
                    "is_shipping": False,
                }
            ],
            vat_breakdown=[
                {"rate": "0.09", "rate_display": "9%", "base": "-10.00", "amount": "-0.90"}
            ],
            recipient_snapshot=self.original.recipient_snapshot,
        )

    def test_detail_page_shows_credit_banner(self) -> None:
        """Credit note detail toont banner met verwijzing naar origineel."""
        url = reverse("orders:invoice_detail", args=[self.credit_note.pk])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn("Creditfactuur", content)
        self.assertIn("MF-2026-0001", content)
        self.assertIn("2 broden niet geleverd", content)

    def test_detail_page_regular_no_credit_banner(self) -> None:
        """Reguliere factuur detail toont geen credit banner."""
        url = reverse("orders:invoice_detail", args=[self.original.pk])
        resp = self.client.get(url)
        content = resp.content.decode()
        # "Creditfactuur" kan voorkomen in correctieformulier knop,
        # maar de credit banner met "Correctie op" mag niet zichtbaar zijn
        self.assertNotIn("Correctie op", content)


class CreditNotePdfViewTest(MadeFlowTestCase):
    """Tests for invoice-based PDF download endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save(update_fields=["kvk_number", "btw_number", "iban"])
        self.credit_note = Invoice.objects.create(
            invoice_number="CN-2026-0001",
            tenant=self.tenant,
            invoice_date=date.today(),
            due_date=date.today(),
            is_credit_note=True,
            total_excl_vat=Decimal("-10.00"),
            total_vat=Decimal("-0.90"),
            total_incl_vat=Decimal("-10.90"),
            line_items=[
                {
                    "product_name": "X",
                    "quantity": -1,
                    "unit_price": "10.00",
                    "tax_rate": "0.09",
                    "line_total": "-10.00",
                    "line_tax": "-0.90",
                    "is_shipping": False,
                }
            ],
            vat_breakdown=[
                {"rate": "0.09", "rate_display": "9%", "base": "-10.00", "amount": "-0.90"}
            ],
            recipient_snapshot={
                "company": "",
                "person": "Test",
                "email": "t@t.com",
                "phone": "",
                "address_lines": [],
                "vat_id": "",
                "kvk_number": "",
            },
        )

    def test_pdf_view_generates_pdf(self) -> None:
        """Invoice PDF view genereert PDF voor credit note."""
        url = reverse("orders:invoice_pdf", args=[self.credit_note.pk])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertIn("creditfactuur", resp["Content-Disposition"])

    def test_pdf_view_anonymous_redirects(self) -> None:
        """Niet-ingelogde gebruiker wordt doorgestuurd."""
        anon = Client()
        url = reverse("orders:invoice_pdf", args=[self.credit_note.pk])
        resp = anon.get(url)
        self.assertEqual(resp.status_code, 302)
