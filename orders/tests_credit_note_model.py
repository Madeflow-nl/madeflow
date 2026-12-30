"""Tests for credit note model, counter, numbering, status, and export dict."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.test import TestCase
from django.utils import timezone

from core.models import Tenant
from orders.models import Invoice, InvoiceCreditCounter
from orders.services.invoice_service import generate_credit_note_number
from products.models import ProductCategory


class CreditNoteTestBase(TestCase):
    """Shared setup for credit note tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

    def _create_invoice(self, **kwargs: Any) -> Invoice:
        """Helper to create an invoice with sensible defaults."""
        defaults: dict[str, Any] = {
            "invoice_number": "TST-2026-0001",
            "tenant": self.tenant,
            "invoice_date": date.today(),
            "due_date": date.today() + timedelta(days=14),
            "total_excl_vat": Decimal("100.00"),
            "total_vat": Decimal("9.00"),
            "total_incl_vat": Decimal("109.00"),
            "line_items": [
                {
                    "product_name": "Brood",
                    "quantity": 10,
                    "unit_price": "10.00",
                    "tax_rate": "0.0900",
                    "line_total": "100.00",
                    "line_tax": "9.00",
                    "is_shipping": False,
                }
            ],
            "vat_breakdown": [
                {"rate": "0.0900", "rate_display": "9%", "base": "100.00", "amount": "9.00"}
            ],
            "recipient_snapshot": {
                "company": "",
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


class CreditNoteFieldTest(CreditNoteTestBase):
    """Tests for credit note fields on Invoice model."""

    def test_is_credit_note_default_false(self) -> None:
        """Bestaande facturen krijgen default is_credit_note=False."""
        invoice = self._create_invoice()
        invoice.refresh_from_db()
        self.assertFalse(invoice.is_credit_note)

    def test_is_credit_note_true(self) -> None:
        """Credit note kan aangemaakt worden met is_credit_note=True."""
        cn = self._create_invoice(
            invoice_number="CN-2026-0001",
            is_credit_note=True,
        )
        cn.refresh_from_db()
        self.assertTrue(cn.is_credit_note)

    def test_credit_for_fk(self) -> None:
        """credit_for verwijst naar originele factuur."""
        original = self._create_invoice()
        cn = self._create_invoice(
            invoice_number="CN-2026-0001",
            is_credit_note=True,
            credit_for=original,
        )
        cn.refresh_from_db()
        self.assertEqual(cn.credit_for_id, original.id)
        assert cn.credit_for is not None
        self.assertEqual(cn.credit_for.invoice_number, "TST-2026-0001")

    def test_credit_for_reverse_relation(self) -> None:
        """Originele factuur toont credit notes via related_name."""
        original = self._create_invoice()
        self._create_invoice(
            invoice_number="CN-2026-0001",
            is_credit_note=True,
            credit_for=original,
        )
        self.assertEqual(original.credit_notes.count(), 1)

    def test_credit_for_set_null_on_delete(self) -> None:
        """Bij verwijderen originele factuur wordt credit_for NULL."""
        original = self._create_invoice()
        cn = self._create_invoice(
            invoice_number="CN-2026-0001",
            is_credit_note=True,
            credit_for=original,
        )
        # Verwijder de originele factuur (geen orders gekoppeld)
        original.delete()
        cn.refresh_from_db()
        self.assertIsNone(cn.credit_for)

    def test_correction_reason_default_empty(self) -> None:
        """correction_reason default is leeg."""
        invoice = self._create_invoice()
        self.assertEqual(invoice.correction_reason, "")

    def test_correction_reason_set(self) -> None:
        """correction_reason kan gezet worden."""
        cn = self._create_invoice(
            invoice_number="CN-2026-0001",
            is_credit_note=True,
            correction_reason="Foutieve hoeveelheid gefactureerd",
        )
        cn.refresh_from_db()
        self.assertEqual(cn.correction_reason, "Foutieve hoeveelheid gefactureerd")


class CreditNoteStatusTest(CreditNoteTestBase):
    """Tests for status property with credit notes."""

    def test_credit_note_status_refund_open_on_create(self) -> None:
        """Nieuwe creditfactuur zonder refund: de bakker moet nog terugbetalen."""
        cn = self._create_invoice(
            invoice_number="CN-2026-0001",
            is_credit_note=True,
        )
        self.assertEqual(cn.status, "refund_open")

    def test_credit_note_sent_is_nooit_open(self) -> None:
        """Verstuurde creditfactuur is niet 'sent' (Open) maar nog terug te betalen."""
        cn = self._create_invoice(
            invoice_number="CN-2026-0001",
            is_credit_note=True,
            sent_at=timezone.now(),
        )
        self.assertEqual(cn.status, "refund_open")

    def test_credit_note_is_paid_telt_niet_als_terugbetaald(self) -> None:
        """is_paid zegt niets over terugbetalen; refunded_at is de bron."""
        cn = self._create_invoice(
            invoice_number="CN-2026-0001",
            is_credit_note=True,
            is_paid=True,
            paid_at=timezone.now(),
        )
        self.assertEqual(cn.status, "refund_open")

    def test_credit_note_never_draft(self) -> None:
        """Creditfactuur is nooit 'draft'."""
        cn = self._create_invoice(
            invoice_number="CN-2026-0001",
            is_credit_note=True,
        )
        self.assertNotEqual(cn.status, "draft")

    def test_credit_note_never_overdue(self) -> None:
        """Creditfactuur wordt niet 'overdue' (geen overdue fase)."""
        cn = self._create_invoice(
            invoice_number="CN-2026-0001",
            is_credit_note=True,
            due_date=date.today() - timedelta(days=30),
        )
        self.assertNotEqual(cn.status, "overdue")

    def test_regular_invoice_status_unchanged(self) -> None:
        """Gewone factuur status logica is niet geraakt."""
        invoice = self._create_invoice()
        self.assertEqual(invoice.status, "draft")

        # Overdue
        invoice_overdue = self._create_invoice(
            invoice_number="TST-2026-0002",
            due_date=date.today() - timedelta(days=1),
            sent_at=timezone.now() - timedelta(days=20),
        )
        self.assertEqual(invoice_overdue.status, "overdue")


class InvoiceCreditCounterTest(CreditNoteTestBase):
    """Tests for InvoiceCreditCounter model."""

    def test_counter_next_number(self) -> None:
        """Eerste call retourneert 1."""
        with transaction.atomic():
            num = InvoiceCreditCounter.next_number(self.tenant, 2026)
        self.assertEqual(num, 1)

    def test_counter_sequential(self) -> None:
        """Opeenvolgende calls -> 1, 2, 3."""
        results = []
        for _ in range(3):
            with transaction.atomic():
                results.append(InvoiceCreditCounter.next_number(self.tenant, 2026))
        self.assertEqual(results, [1, 2, 3])

    def test_counter_year_isolation(self) -> None:
        """Ander jaar = aparte teller."""
        with transaction.atomic():
            n_2026 = InvoiceCreditCounter.next_number(self.tenant, 2026)
        with transaction.atomic():
            n_2027 = InvoiceCreditCounter.next_number(self.tenant, 2027)
        self.assertEqual(n_2026, 1)
        self.assertEqual(n_2027, 1)

    def test_counter_unique_together(self) -> None:
        """unique_together constraint op (tenant, year)."""
        self.assertIn(
            ("tenant", "year"),
            InvoiceCreditCounter._meta.unique_together,
        )

    def test_counter_race_safe_f_expression(self) -> None:
        """Counter gebruikt F() expression (atomair op DB-niveau)."""
        with transaction.atomic():
            InvoiceCreditCounter.next_number(self.tenant, 2026)
        counter = InvoiceCreditCounter.objects.get(tenant=self.tenant, year=2026)
        self.assertEqual(counter.last_number, 1)

        with transaction.atomic():
            InvoiceCreditCounter.next_number(self.tenant, 2026)
        counter.refresh_from_db()
        self.assertEqual(counter.last_number, 2)


class GenerateCreditNoteNumberTest(CreditNoteTestBase):
    """Tests for generate_credit_note_number service function."""

    def test_generates_cn_prefix(self) -> None:
        """Default prefix 'CN' wordt gebruikt."""
        number = generate_credit_note_number(self.tenant)
        year = date.today().year
        self.assertEqual(number, f"CN-{year}-0001")

    def test_sequential_numbers(self) -> None:
        """Opeenvolgende nummers."""
        n1 = generate_credit_note_number(self.tenant)
        n2 = generate_credit_note_number(self.tenant)
        year = date.today().year
        self.assertEqual(n1, f"CN-{year}-0001")
        self.assertEqual(n2, f"CN-{year}-0002")

    def test_custom_prefix(self) -> None:
        """Tenant met aangepast credit_note_prefix."""
        Tenant.objects.filter(pk=self.tenant.pk).update(credit_note_prefix="CR")
        self.tenant.refresh_from_db()
        number = generate_credit_note_number(self.tenant)
        year = date.today().year
        self.assertEqual(number, f"CR-{year}-0001")

    def test_independent_from_invoice_counter(self) -> None:
        """Credit note nummering is onafhankelijk van invoice nummering."""
        from orders.models import InvoiceCounter

        # Genereer een paar factuurnummers
        with transaction.atomic():
            InvoiceCounter.next_number(self.tenant, date.today().year)
        with transaction.atomic():
            InvoiceCounter.next_number(self.tenant, date.today().year)

        # Credit note nummering start bij 1
        number = generate_credit_note_number(self.tenant)
        year = date.today().year
        self.assertEqual(number, f"CN-{year}-0001")


class ExportDictTest(CreditNoteTestBase):
    """Tests for Invoice.to_export_dict()."""

    def test_export_dict_regular_invoice(self) -> None:
        """Export dict voor gewone factuur."""
        invoice = self._create_invoice()
        d = invoice.to_export_dict()

        self.assertEqual(d["invoice_number"], "TST-2026-0001")
        self.assertEqual(d["invoice_date"], invoice.invoice_date.isoformat())
        self.assertEqual(d["due_date"], invoice.due_date.isoformat())
        self.assertFalse(d["is_credit_note"])
        self.assertIsNone(d["credit_for_number"])
        self.assertEqual(d["total_excl_vat"], "100.00")
        self.assertEqual(d["total_vat"], "9.00")
        self.assertEqual(d["total_incl_vat"], "109.00")
        self.assertEqual(d["status"], "draft")
        self.assertFalse(d["is_paid"])
        self.assertIsNone(d["paid_at"])
        self.assertEqual(d["tenant_name"], self.tenant.name)
        self.assertIsInstance(d["recipient"], dict)
        self.assertIsInstance(d["line_items"], list)
        self.assertIsInstance(d["vat_breakdown"], list)

    def test_export_dict_credit_note(self) -> None:
        """Export dict voor creditfactuur met credit_for."""
        original = self._create_invoice()
        cn = self._create_invoice(
            invoice_number="CN-2026-0001",
            is_credit_note=True,
            credit_for=original,
        )
        d = cn.to_export_dict()

        self.assertTrue(d["is_credit_note"])
        self.assertEqual(d["credit_for_number"], "TST-2026-0001")
        self.assertEqual(d["status"], "refund_open")

    def test_export_dict_paid_invoice(self) -> None:
        """Export dict voor betaalde factuur met paid_at."""
        paid_at = timezone.now()
        invoice = self._create_invoice(is_paid=True, paid_at=paid_at)
        d = invoice.to_export_dict()

        self.assertTrue(d["is_paid"])
        self.assertEqual(d["paid_at"], paid_at.isoformat())
        self.assertEqual(d["status"], "paid")

    def test_export_dict_serializable(self) -> None:
        """Alle waarden in export dict zijn JSON-serializable types."""
        import json

        invoice = self._create_invoice()
        d = invoice.to_export_dict()
        # Moet niet falen
        json.dumps(d)


class TenantCreditNotePrefixTest(TestCase):
    """Tests for Tenant.credit_note_prefix field."""

    def test_default_prefix(self) -> None:
        """Default credit_note_prefix is 'CN'."""
        tenant = Tenant.load()
        self.assertEqual(tenant.credit_note_prefix, "CN")


class ProductCategoryLedgerTest(TestCase):
    """Tests for ProductCategory.ledger_category field."""

    def test_default_empty(self) -> None:
        """Default ledger_category is leeg."""
        tenant = Tenant.load()
        cat = ProductCategory.objects.create(
            tenant=tenant,
            name="Test Cat",
            slug="test-cat",
        )
        cat.refresh_from_db()
        self.assertEqual(cat.ledger_category, "")

    def test_set_ledger_category(self) -> None:
        """ledger_category kan gezet worden."""
        tenant = Tenant.load()
        cat = ProductCategory.objects.create(
            tenant=tenant,
            name="Broden",
            slug="broden",
            ledger_category="8400",
        )
        cat.refresh_from_db()
        self.assertEqual(cat.ledger_category, "8400")
