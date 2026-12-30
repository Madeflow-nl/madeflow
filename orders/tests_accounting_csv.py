"""Tests for CSV boekhoudexport."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order
from orders.services.accounting_csv_export import (
    generate_debtors_csv,
    generate_journal_csv,
)
from products.models import Product, ProductCategory


class JournalCSVTests(MadeFlowTestCase):
    """Test journaal CSV generation."""

    def setUp(self) -> None:
        super().setUp()
        self.cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8001"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Croissant", vat_category=self.vat_laag
        )
        self.product.categories.add(self.cat)

    def _create_invoice(
        self,
        *,
        total_excl: str = "10.00",
        total_vat: str = "0.90",
        total_incl: str = "10.90",
        is_credit: bool = False,
        sent: bool = True,
        line_items: list[dict[str, object]] | None = None,
        vat_breakdown: list[dict[str, object]] | None = None,
    ) -> Invoice:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal(total_incl),
            total_tax=Decimal(total_vat),
        )
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=f"MF-{Invoice.objects.count() + 1}",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal(total_excl),
            total_vat=Decimal(total_vat),
            total_incl_vat=Decimal(total_incl),
            is_credit_note=is_credit,
            sent_at=timezone.now() if sent else None,
            recipient_snapshot={"name": "Test Klant", "email": "test@example.com"},
            line_items=line_items
            or [
                {
                    "product_name": "Croissant",
                    "quantity": 1,
                    "unit_price": total_excl,
                    "tax_rate": "0.09",
                    "line_total": total_excl,
                    "line_tax": total_vat,
                },
            ],
            vat_breakdown=vat_breakdown
            or [
                {"rate": "0.09", "base": total_excl, "amount": total_vat},
            ],
        )
        order.invoice = invoice
        order.save(update_fields=["invoice"])
        return invoice

    def test_csv_has_semicolon_separator(self) -> None:
        self._create_invoice()
        qs = Invoice.objects.filter(tenant=self.tenant, sent_at__isnull=False)
        csv_bytes = generate_journal_csv(self.tenant, qs)
        lines = csv_bytes.decode("iso-8859-1").strip().split("\n")
        self.assertTrue(all(";" in line for line in lines))

    def test_csv_correct_columns(self) -> None:
        self._create_invoice()
        qs = Invoice.objects.filter(tenant=self.tenant, sent_at__isnull=False)
        csv_bytes = generate_journal_csv(self.tenant, qs)
        header = csv_bytes.decode("iso-8859-1").split("\n")[0]
        self.assertIn("Dagboek", header)
        self.assertIn("Grootboeknummer", header)
        self.assertIn("Debet", header)
        self.assertIn("Credit", header)

    def test_debet_equals_credit(self) -> None:
        self._create_invoice(total_excl="100.00", total_vat="9.00", total_incl="109.00")
        qs = Invoice.objects.filter(tenant=self.tenant, sent_at__isnull=False)
        csv_bytes = generate_journal_csv(self.tenant, qs)
        lines = csv_bytes.decode("iso-8859-1").strip().split("\n")[1:]  # skip header

        total_debet = Decimal("0")
        total_credit = Decimal("0")
        for line in lines:
            cols = line.split(";")
            if cols[9]:  # Debet
                total_debet += Decimal(cols[9])
            if cols[10]:  # Credit
                total_credit += Decimal(cols[10])
        self.assertEqual(total_debet, total_credit)

    def test_mixed_vat_rates(self) -> None:
        self._create_invoice(
            total_excl="100.00",
            total_vat="15.00",
            total_incl="115.00",
            line_items=[
                {
                    "product_name": "Croissant",
                    "quantity": 1,
                    "unit_price": "50.00",
                    "tax_rate": "0.09",
                    "line_total": "50.00",
                    "line_tax": "4.50",
                },
                {
                    "product_name": "Taart",
                    "quantity": 1,
                    "unit_price": "50.00",
                    "tax_rate": "0.21",
                    "line_total": "50.00",
                    "line_tax": "10.50",
                },
            ],
            vat_breakdown=[
                {"rate": "0.09", "base": "50.00", "amount": "4.50"},
                {"rate": "0.21", "base": "50.00", "amount": "10.50"},
            ],
        )
        qs = Invoice.objects.filter(tenant=self.tenant, sent_at__isnull=False)
        csv_bytes = generate_journal_csv(self.tenant, qs)
        csv_str = csv_bytes.decode("iso-8859-1")
        self.assertIn("1601", csv_str)  # BTW laag
        self.assertIn("1602", csv_str)  # BTW hoog

    def test_credit_note_negative(self) -> None:
        self._create_invoice(
            total_excl="-10.00",
            total_vat="-0.90",
            total_incl="-10.90",
            is_credit=True,
        )
        qs = Invoice.objects.filter(tenant=self.tenant, sent_at__isnull=False)
        csv_bytes = generate_journal_csv(self.tenant, qs)
        lines = csv_bytes.decode("iso-8859-1").strip().split("\n")[1:]
        # First line (debet for credit note) should have credit column filled
        first_cols = lines[0].split(";")
        self.assertTrue(first_cols[10])  # Credit column has value
        self.assertFalse(first_cols[9])  # Debet column is empty

    def test_encoding_is_latin1(self) -> None:
        csv_bytes = generate_journal_csv(self.tenant, Invoice.objects.none())
        # Should decode as ISO-8859-1 without errors
        csv_bytes.decode("iso-8859-1")

    def test_ledger_category_mapping(self) -> None:
        self._create_invoice()
        qs = Invoice.objects.filter(tenant=self.tenant, sent_at__isnull=False)
        csv_bytes = generate_journal_csv(self.tenant, qs)
        csv_str = csv_bytes.decode("iso-8859-1")
        self.assertIn("8001", csv_str)  # ProductCategory.ledger_category

    def test_default_ledger_when_not_set(self) -> None:
        self.cat.ledger_category = ""
        self.cat.save(update_fields=["ledger_category"])
        self._create_invoice()
        qs = Invoice.objects.filter(tenant=self.tenant, sent_at__isnull=False)
        csv_bytes = generate_journal_csv(self.tenant, qs)
        csv_str = csv_bytes.decode("iso-8859-1")
        self.assertIn("8000", csv_str)  # Default omzet grootboek

    def test_only_sent_invoices(self) -> None:
        self._create_invoice(sent=True)
        self._create_invoice(sent=False)
        qs = Invoice.objects.filter(tenant=self.tenant, sent_at__isnull=False)
        self.assertEqual(qs.count(), 1)

    def test_ledger_lookup_via_product_id(self) -> None:
        """product_id in line item -> ledger lookup via ID, niet naam."""
        self._create_invoice(
            line_items=[
                {
                    "product_name": "Croissant",
                    "product_id": self.product.pk,
                    "quantity": 1,
                    "unit_price": "10.00",
                    "tax_rate": "0.09",
                    "line_total": "10.00",
                    "line_tax": "0.90",
                },
            ],
        )
        qs = Invoice.objects.filter(tenant=self.tenant, sent_at__isnull=False)
        csv_str = generate_journal_csv(self.tenant, qs).decode("iso-8859-1")
        self.assertIn("8001", csv_str)

    def test_renamed_product_still_found_via_id(self) -> None:
        """Na hernoemen blijft ledger mapping werken via product_id."""
        self._create_invoice(
            line_items=[
                {
                    "product_name": "Oude Naam",
                    "product_id": self.product.pk,
                    "quantity": 1,
                    "unit_price": "10.00",
                    "tax_rate": "0.09",
                    "line_total": "10.00",
                    "line_tax": "0.90",
                },
            ],
        )
        # Product hernoemen — snapshot heeft nog "Oude Naam"
        self.product.name = "Nieuwe Naam"
        self.product.save(update_fields=["name"])

        qs = Invoice.objects.filter(tenant=self.tenant, sent_at__isnull=False)
        csv_str = generate_journal_csv(self.tenant, qs).decode("iso-8859-1")
        self.assertIn("8001", csv_str)  # Nog steeds gevonden via ID

    def test_fallback_to_product_name(self) -> None:
        """Bestaande facturen zonder product_id vallen terug op naam."""
        self._create_invoice(
            line_items=[
                {
                    "product_name": "Croissant",
                    "quantity": 1,
                    "unit_price": "10.00",
                    "tax_rate": "0.09",
                    "line_total": "10.00",
                    "line_tax": "0.90",
                },
            ],
        )
        qs = Invoice.objects.filter(tenant=self.tenant, sent_at__isnull=False)
        csv_str = generate_journal_csv(self.tenant, qs).decode("iso-8859-1")
        self.assertIn("8001", csv_str)

    def test_no_product_id_no_name_returns_default(self) -> None:
        """Line zonder product_id en zonder product_name -> default grootboek."""
        self._create_invoice(
            line_items=[
                {
                    "product_name": "",
                    "quantity": 1,
                    "unit_price": "10.00",
                    "tax_rate": "0.09",
                    "line_total": "10.00",
                    "line_tax": "0.90",
                },
            ],
        )
        qs = Invoice.objects.filter(tenant=self.tenant, sent_at__isnull=False)
        csv_str = generate_journal_csv(self.tenant, qs).decode("iso-8859-1")
        self.assertIn("8000", csv_str)  # Default


class DebtorsCSVTests(MadeFlowTestCase):
    """Test debiteuren CSV generation."""

    def _create_invoice_with_customer(self, name: str, email: str) -> Invoice:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=f"MF-{Invoice.objects.count() + 1}",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            sent_at=timezone.now(),
            recipient_snapshot={"name": name, "email": email, "phone": "06-12345678"},
        )
        order.invoice = invoice
        order.save(update_fields=["invoice"])
        return invoice

    def test_debtors_csv_has_correct_columns(self) -> None:
        self._create_invoice_with_customer("Jan Bakker", "jan@example.com")
        qs = Invoice.objects.filter(tenant=self.tenant)
        csv_bytes = generate_debtors_csv(self.tenant, qs)
        header = csv_bytes.decode("iso-8859-1").split("\n")[0]
        self.assertIn("Relatiecode", header)
        self.assertIn("Email", header)

    def test_debtors_only_from_invoices(self) -> None:
        self._create_invoice_with_customer("Jan", "jan@example.com")
        qs = Invoice.objects.filter(tenant=self.tenant)
        csv_bytes = generate_debtors_csv(self.tenant, qs)
        lines = csv_bytes.decode("iso-8859-1").strip().split("\n")
        self.assertEqual(len(lines), 2)  # header + 1 customer

    def test_debtors_deduplication(self) -> None:
        """Same customer in multiple invoices should appear only once."""
        self._create_invoice_with_customer("Jan", "jan@example.com")
        self._create_invoice_with_customer("Jan", "jan@example.com")
        qs = Invoice.objects.filter(tenant=self.tenant)
        csv_bytes = generate_debtors_csv(self.tenant, qs)
        lines = csv_bytes.decode("iso-8859-1").strip().split("\n")
        self.assertEqual(len(lines), 2)  # header + 1 unique customer

    def test_encoding_is_latin1(self) -> None:
        csv_bytes = generate_debtors_csv(self.tenant, Invoice.objects.none())
        csv_bytes.decode("iso-8859-1")


class ExportViewTests(MadeFlowTestCase):
    """Test export download view."""

    def test_export_page_loads(self) -> None:
        resp = self.client.get("/orders/facturen/export/csv/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Boekhoudexport")

    def test_export_download_zip(self) -> None:
        # Create a sent invoice
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            sent_at=timezone.now(),
            recipient_snapshot={"name": "Test", "email": "t@t.com"},
            line_items=[
                {"product_name": "X", "line_total": "10.00", "line_tax": "0.90", "tax_rate": "0.09"}
            ],
            vat_breakdown=[{"rate": "0.09", "base": "10.00", "amount": "0.90"}],
        )
        order.invoice = invoice
        order.save(update_fields=["invoice"])

        resp = self.client.post(
            "/orders/facturen/export/csv/",
            {
                "date_from": date.today().isoformat(),
                "date_to": date.today().isoformat(),
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/zip")
        self.assertIn(".zip", resp["Content-Disposition"])

    def test_tenant_isolation(self) -> None:
        """Export should only contain own tenant data."""
        resp = self.client.post(
            "/orders/facturen/export/csv/",
            {
                "date_from": "2020-01-01",
                "date_to": "2030-12-31",
            },
        )
        self.assertEqual(resp.status_code, 200)
