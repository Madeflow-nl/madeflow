"""Tests for Invoice and InvoiceCounter models."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase
from django.utils import timezone

from core.models import Tenant
from core.test_utils import TempMediaMixin
from customers.models import Customer
from orders.models import Invoice, InvoiceCounter, Order, OrderLine
from products.models import Product, VatCategory


class InvoiceModelTestBase(TestCase):
    """Shared setup for Invoice/InvoiceCounter tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )

        self.vat_laag, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="laag",
            defaults={"description": "Laag BTW-tarief", "rate": Decimal("0.09")},
        )
        self.vat_hoog, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"description": "Hoog BTW-tarief", "rate": Decimal("0.21")},
        )

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )

        self.shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIP-001",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_hoog,
        )

    def _create_invoice(self, **kwargs: Any) -> Invoice:
        """Helper to create an invoice with sensible defaults."""
        defaults: dict[str, Any] = {
            "invoice_number": "TST-2026-0001",
            "tenant": self.tenant,
            "invoice_date": date.today(),
            "due_date": date.today() + timedelta(days=14),
            "total_excl_vat": Decimal("10.00"),
            "total_vat": Decimal("0.90"),
            "total_incl_vat": Decimal("10.90"),
            "line_items": [
                {
                    "product_name": "Brood",
                    "quantity": 2,
                    "unit_price": "5.00",
                    "tax_rate": "0.0900",
                    "line_total": "10.00",
                    "line_tax": "0.90",
                    "is_shipping": False,
                }
            ],
            "vat_breakdown": [
                {"rate": "0.0900", "rate_display": "9%", "base": "10.00", "amount": "0.90"}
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

    def _create_order(self, invoice: Invoice | None = None, **kwargs: Any) -> Order:
        """Helper to create an order with sensible defaults."""
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("10.90"),
            "invoice": invoice,
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)


class InvoiceCreateTest(InvoiceModelTestBase):
    """Tests for Invoice model creation and field storage."""

    def test_invoice_create(self) -> None:
        """Invoice aanmaken met alle velden incl. JSON snapshots."""
        invoice = self._create_invoice()
        invoice.refresh_from_db()

        self.assertEqual(invoice.invoice_number, "TST-2026-0001")
        self.assertEqual(invoice.tenant, self.tenant)
        self.assertEqual(invoice.invoice_date, date.today())
        self.assertEqual(invoice.total_excl_vat, Decimal("10.00"))
        self.assertEqual(invoice.total_vat, Decimal("0.90"))
        self.assertEqual(invoice.total_incl_vat, Decimal("10.90"))
        self.assertFalse(invoice.is_paid)
        self.assertIsNone(invoice.paid_at)
        self.assertEqual(invoice.payment_link_url, "")
        self.assertEqual(invoice.external_reference, "")
        self.assertIsNone(invoice.pdf_generated_at)
        self.assertIsNone(invoice.sent_at)

    def test_invoice_number_unique(self) -> None:
        """Dubbel factuurnummer -> IntegrityError."""
        self._create_invoice(invoice_number="DUP-2026-0001")
        with self.assertRaises(IntegrityError):
            self._create_invoice(invoice_number="DUP-2026-0001")

    def test_invoice_number_max_length(self) -> None:
        """Lang prefix (10 chars) + format past in max_length=30."""
        long_number = "BAKKERIJ01-2026-0001"  # 20 chars, past in 30
        invoice = self._create_invoice(invoice_number=long_number)
        invoice.refresh_from_db()
        self.assertEqual(invoice.invoice_number, long_number)


class InvoiceForeignKeyTest(InvoiceModelTestBase):
    """Tests for Invoice FK relationships."""

    def test_invoice_tenant_fk(self) -> None:
        """Tenant direct via FK, niet via orders."""
        invoice = self._create_invoice()
        self.assertEqual(invoice.tenant_id, self.tenant.id)
        self.assertEqual(invoice.tenant, self.tenant)

    def test_invoice_tenant_protect(self) -> None:
        """Tenant verwijderen met factuur -> ProtectedError."""
        self._create_invoice()
        with self.assertRaises(ProtectedError):
            self.tenant.delete()

    def test_invoice_order_protect(self) -> None:
        """Invoice verwijderen met gekoppelde order -> ProtectedError."""
        invoice = self._create_invoice()
        self._create_order(invoice=invoice)
        with self.assertRaises(ProtectedError):
            invoice.delete()

    def test_order_invoice_fk(self) -> None:
        """Order koppelen aan Invoice werkt."""
        invoice = self._create_invoice()
        order = self._create_order(invoice=invoice)
        order.refresh_from_db()
        self.assertEqual(order.invoice, invoice)

    def test_multiple_orders_one_invoice(self) -> None:
        """Meerdere orders naar 1 Invoice."""
        invoice = self._create_invoice()
        self._create_order(invoice=invoice)
        self._create_order(invoice=invoice)
        self.assertEqual(invoice.orders.count(), 2)


class InvoicePropertyTest(TempMediaMixin, InvoiceModelTestBase):
    """Tests for Invoice computed properties."""

    def test_invoice_is_overdue(self) -> None:
        """True als onbetaald + over due_date."""
        invoice = self._create_invoice(
            due_date=date.today() - timedelta(days=1),
            is_paid=False,
        )
        self.assertTrue(invoice.is_overdue)

    def test_invoice_is_overdue_paid(self) -> None:
        """False als betaald, ook over due_date."""
        invoice = self._create_invoice(
            due_date=date.today() - timedelta(days=1),
            is_paid=True,
        )
        self.assertFalse(invoice.is_overdue)

    def test_invoice_has_pdf(self) -> None:
        """True als pdf_file + pdf_generated_at aanwezig."""
        invoice = self._create_invoice()
        invoice.pdf_file = SimpleUploadedFile("test.pdf", b"PDF content")
        invoice.pdf_generated_at = timezone.now()
        invoice.save()
        self.assertTrue(invoice.has_pdf)

    def test_invoice_has_pdf_no_file(self) -> None:
        """False als pdf_generated_at is None."""
        invoice = self._create_invoice()
        self.assertFalse(invoice.has_pdf)

    def test_invoice_status_draft(self) -> None:
        """Geen PDF -> 'draft'."""
        invoice = self._create_invoice()
        self.assertEqual(invoice.status, "draft")

    def test_invoice_status_final(self) -> None:
        """PDF maar niet verstuurd -> 'final'."""
        invoice = self._create_invoice()
        invoice.pdf_file = SimpleUploadedFile("test.pdf", b"PDF content")
        invoice.pdf_generated_at = timezone.now()
        invoice.save()
        self.assertEqual(invoice.status, "final")

    def test_invoice_status_sent(self) -> None:
        """Verstuurd maar niet betaald -> 'sent'."""
        invoice = self._create_invoice()
        invoice.pdf_file = SimpleUploadedFile("test.pdf", b"PDF content")
        invoice.pdf_generated_at = timezone.now()
        invoice.sent_at = timezone.now()
        invoice.save()
        self.assertEqual(invoice.status, "sent")

    def test_invoice_status_paid(self) -> None:
        """Betaald -> 'paid'."""
        invoice = self._create_invoice(is_paid=True, paid_at=timezone.now())
        self.assertEqual(invoice.status, "paid")

    def test_invoice_status_overdue(self) -> None:
        """Verstuurd, over vervaldatum, niet betaald -> 'overdue'."""
        invoice = self._create_invoice(
            due_date=date.today() - timedelta(days=1),
            is_paid=False,
            sent_at=timezone.now() - timedelta(days=20),
        )
        self.assertEqual(invoice.status, "overdue")

    def test_unsent_invoice_past_due_is_not_overdue(self) -> None:
        """Een factuur die de klant nooit kreeg kan niet te laat betaald zijn."""
        invoice = self._create_invoice(
            due_date=date.today() - timedelta(days=30),
            is_paid=False,
            sent_at=None,
        )
        self.assertEqual(invoice.status, "draft")


class InvoiceJsonFieldTest(InvoiceModelTestBase):
    """Tests for Invoice JSON snapshot fields."""

    def test_invoice_line_items_json(self) -> None:
        """line_items correct opgeslagen en uitleesbaar."""
        items = [
            {
                "product_name": "Brood",
                "quantity": 2,
                "unit_price": "5.00",
                "tax_rate": "0.0900",
                "line_total": "10.00",
                "line_tax": "0.90",
                "is_shipping": False,
            },
            {
                "product_name": "Croissant",
                "quantity": 3,
                "unit_price": "2.50",
                "tax_rate": "0.0900",
                "line_total": "7.50",
                "line_tax": "0.68",
                "is_shipping": False,
            },
        ]
        invoice = self._create_invoice(line_items=items)
        invoice.refresh_from_db()
        self.assertEqual(len(invoice.line_items), 2)
        self.assertEqual(invoice.line_items[0]["product_name"], "Brood")
        self.assertEqual(invoice.line_items[1]["quantity"], 3)

    def test_invoice_vat_breakdown_json(self) -> None:
        """vat_breakdown correct opgeslagen."""
        breakdown = [
            {"rate": "0.0900", "rate_display": "9%", "base": "10.00", "amount": "0.90"},
            {"rate": "0.2100", "rate_display": "21%", "base": "5.95", "amount": "1.25"},
        ]
        invoice = self._create_invoice(vat_breakdown=breakdown)
        invoice.refresh_from_db()
        self.assertEqual(len(invoice.vat_breakdown), 2)
        self.assertEqual(invoice.vat_breakdown[0]["rate_display"], "9%")
        self.assertEqual(invoice.vat_breakdown[1]["amount"], "1.25")

    def test_invoice_recipient_snapshot_json(self) -> None:
        """recipient_snapshot correct opgeslagen."""
        recipient = {
            "company": "Bakkerij Jansen",
            "person": "Jan Jansen",
            "email": "jan@bakkerij.nl",
            "phone": "06-12345678",
            "address_lines": ["Bakstraat 1", "1234 AB Broodstad"],
            "vat_id": "NL999999999B01",
            "kvk_number": "87654321",
        }
        invoice = self._create_invoice(recipient_snapshot=recipient)
        invoice.refresh_from_db()
        self.assertEqual(invoice.recipient_snapshot["company"], "Bakkerij Jansen")
        self.assertEqual(len(invoice.recipient_snapshot["address_lines"]), 2)
        self.assertEqual(invoice.recipient_snapshot["vat_id"], "NL999999999B01")


class InvoiceCounterTest(InvoiceModelTestBase):
    """Tests for InvoiceCounter atomic number generation."""

    def test_counter_next_number(self) -> None:
        """Eerste call retourneert 1."""
        with transaction.atomic():
            num = InvoiceCounter.next_number(self.tenant, 2026)
        self.assertEqual(num, 1)

    def test_counter_next_number_sequential(self) -> None:
        """Twee calls -> 1, dan 2."""
        with transaction.atomic():
            n1 = InvoiceCounter.next_number(self.tenant, 2026)
        with transaction.atomic():
            n2 = InvoiceCounter.next_number(self.tenant, 2026)
        self.assertEqual(n1, 1)
        self.assertEqual(n2, 2)

    def test_counter_year_isolation(self) -> None:
        """Ander jaar = apart teller, beide starten bij 1."""
        with transaction.atomic():
            n_2026 = InvoiceCounter.next_number(self.tenant, 2026)
        with transaction.atomic():
            n_2027 = InvoiceCounter.next_number(self.tenant, 2027)
        self.assertEqual(n_2026, 1)
        self.assertEqual(n_2027, 1)

    def test_counter_tenant_isolation(self) -> None:
        """Andere tenant = apart teller via unique_together constraint."""
        # Tenant is singleton, so we verify isolation via InvoiceCounter records.
        # Two counters for the same year but different tenant_id should be independent.
        with transaction.atomic():
            n1 = InvoiceCounter.next_number(self.tenant, 2026)
        self.assertEqual(n1, 1)

        # Verify counter was created for this tenant+year
        counter = InvoiceCounter.objects.get(tenant=self.tenant, year=2026)
        self.assertEqual(counter.last_number, 1)

        # Verify unique_together constraint exists
        self.assertIn(
            ("tenant", "year"),
            InvoiceCounter._meta.unique_together,
        )


class OrderLineTaxRateTest(InvoiceModelTestBase):
    """Tests for OrderLine.tax_rate snapshot field."""

    def test_orderline_tax_rate_snapshot(self) -> None:
        """tax_rate wordt correct opgeslagen bij aanmaken."""
        order = self._create_order()
        line = OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )
        line.refresh_from_db()
        self.assertEqual(line.tax_rate, Decimal("0.0900"))


class InvoiceReminderStageTest(InvoiceModelTestBase):
    """Tests voor de afgeleide herinneringstrede en het aanmaning-spoor."""

    def test_stage_zero_without_reminders(self) -> None:
        invoice = self._create_invoice()
        self.assertEqual(invoice.reminder_stage, 0)

    def test_stage_follows_reminder_count(self) -> None:
        invoice = self._create_invoice(reminder_count=1)
        self.assertEqual(invoice.reminder_stage, 1)

    def test_stage_caps_at_two(self) -> None:
        """De aanmaning is een eigen spoor, geen derde trede."""
        invoice = self._create_invoice(reminder_count=5)
        self.assertEqual(invoice.reminder_stage, 2)

    def test_dunning_not_ready_by_default(self) -> None:
        invoice = self._create_invoice()
        self.assertIsNone(invoice.dunning_ready_at)
        self.assertIsNone(invoice.dunning_sent_at)
        self.assertFalse(invoice.is_dunning_ready)

    def test_dunning_ready_when_staged_and_unsent(self) -> None:
        invoice = self._create_invoice(dunning_ready_at=timezone.now())
        self.assertTrue(invoice.is_dunning_ready)

    def test_dunning_not_ready_once_sent(self) -> None:
        now = timezone.now()
        invoice = self._create_invoice(dunning_ready_at=now, dunning_sent_at=now)
        self.assertFalse(invoice.is_dunning_ready)

    def test_dunning_not_ready_when_paid(self) -> None:
        """Een betaalde factuur mag geen aanmaning-knop meer tonen."""
        invoice = self._create_invoice(dunning_ready_at=timezone.now(), is_paid=True)
        self.assertFalse(invoice.is_dunning_ready)
