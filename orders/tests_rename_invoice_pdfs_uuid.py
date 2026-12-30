"""Tests voor rename_invoice_pdfs_uuid management command."""

from __future__ import annotations

import hashlib
import os
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO

from django.core.files.base import ContentFile
from django.core.management import call_command

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from core.test_utils import TempMediaMixin
from orders.models import Invoice


def _make_invoice(
    tenant: Tenant,
    *,
    invoice_number: str,
    is_credit: bool = False,
) -> Invoice:
    today = date.today()
    return Invoice.objects.create(
        tenant=tenant,
        invoice_number=invoice_number,
        invoice_date=today,
        due_date=today + timedelta(days=30),
        total_excl_vat=Decimal("100.00"),
        total_vat=Decimal("9.00"),
        total_incl_vat=Decimal("109.00"),
        is_credit_note=is_credit,
        recipient_snapshot={"person": "Test", "email": "test@example.com"},
    )


def _save_pdf_default(
    invoice: Invoice,
    filename: str,
    content: bytes = b"%PDF-test",
) -> None:
    """Save via FileField; upload_to puts the file in the current year directory."""
    invoice.pdf_file.save(filename, ContentFile(content), save=True)


def _save_pdf_at_path(
    invoice: Invoice,
    full_path: str,
    content: bytes = b"%PDF-test",
) -> None:
    """Save at an explicit path, bypassing upload_to (for year-preservation tests)."""
    saved_name = invoice.pdf_file.storage.save(full_path, ContentFile(content))
    invoice.pdf_file.name = saved_name
    invoice.save(update_fields=["pdf_file"])


class RenameInvoicePdfsUuidTests(TempMediaMixin, MadeFlowTestCase):
    """Happy path en edge cases binnen één tenant."""

    def test_renames_invoice_with_legacy_filename(self) -> None:
        invoice = _make_invoice(self.tenant, invoice_number="MF-2026-0001")
        _save_pdf_default(invoice, "factuur-MF-2026-0001.pdf", content=b"%PDF-original-bytes")
        old_name = invoice.pdf_file.name
        old_path = invoice.pdf_file.path
        with invoice.pdf_file.open("rb") as f:
            old_hash = hashlib.sha256(f.read()).hexdigest()

        call_command("rename_invoice_pdfs_uuid", stdout=StringIO())

        invoice.refresh_from_db()
        self.assertRegex(
            invoice.pdf_file.name,
            r"^tenants/\d+/invoices/pdf/\d{4}/factuur-MF-2026-0001-[0-9a-f]{32}\.pdf$",
        )
        self.assertNotEqual(invoice.pdf_file.name, old_name)
        self.assertTrue(os.path.exists(invoice.pdf_file.path))
        self.assertFalse(os.path.exists(old_path))

        with invoice.pdf_file.open("rb") as f:
            new_hash = hashlib.sha256(f.read()).hexdigest()
        self.assertEqual(old_hash, new_hash)

    def test_skips_invoice_with_full_uuid_filename(self) -> None:
        invoice = _make_invoice(self.tenant, invoice_number="MF-2026-0002")
        _save_pdf_default(invoice, "factuur-MF-2026-0002-a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6.pdf")
        original_name = invoice.pdf_file.name

        call_command("rename_invoice_pdfs_uuid", stdout=StringIO())

        invoice.refresh_from_db()
        self.assertEqual(invoice.pdf_file.name, original_name)

    def test_upgrades_legacy_8hex_filename(self) -> None:
        # Legacy 8-hex suffix (32-bit, te zwak) moet juist ge-upgrade worden naar
        # de volle 32-hex suffix - niet geskipt.
        invoice = _make_invoice(self.tenant, invoice_number="MF-2026-0009")
        _save_pdf_default(invoice, "factuur-MF-2026-0009-a1b2c3d4.pdf")
        original_name = invoice.pdf_file.name

        call_command("rename_invoice_pdfs_uuid", stdout=StringIO())

        invoice.refresh_from_db()
        self.assertNotEqual(invoice.pdf_file.name, original_name)
        self.assertRegex(invoice.pdf_file.name, r"-[0-9a-f]{32}\.pdf$")

    def test_dry_run_does_not_modify(self) -> None:
        invoice = _make_invoice(self.tenant, invoice_number="MF-2026-0003")
        _save_pdf_default(invoice, "factuur-MF-2026-0003.pdf")
        original_name = invoice.pdf_file.name
        original_path = invoice.pdf_file.path

        out = StringIO()
        call_command("rename_invoice_pdfs_uuid", "--dry-run", stdout=out)

        invoice.refresh_from_db()
        self.assertEqual(invoice.pdf_file.name, original_name)
        self.assertTrue(os.path.exists(original_path))
        self.assertIn("[DRY RUN]", out.getvalue())
        self.assertIn("Would rename", out.getvalue())

    def test_credit_note_uses_credit_prefix(self) -> None:
        invoice = _make_invoice(self.tenant, invoice_number="MF-2026-0004", is_credit=True)
        _save_pdf_default(invoice, "creditfactuur-MF-2026-0004.pdf")

        call_command("rename_invoice_pdfs_uuid", stdout=StringIO())

        invoice.refresh_from_db()
        basename = os.path.basename(invoice.pdf_file.name)
        self.assertTrue(basename.startswith("creditfactuur-MF-2026-0004-"))
        self.assertRegex(basename, r"-[0-9a-f]{32}\.pdf$")

    def test_preserves_year_directory(self) -> None:
        invoice = _make_invoice(self.tenant, invoice_number="MF-2024-0001")
        target_dir = f"tenants/{self.tenant.pk}/invoices/pdf/2024"
        _save_pdf_at_path(invoice, f"{target_dir}/factuur-MF-2024-0001.pdf")

        call_command("rename_invoice_pdfs_uuid", stdout=StringIO())

        invoice.refresh_from_db()
        self.assertIn("/pdf/2024/", invoice.pdf_file.name)
        self.assertRegex(
            invoice.pdf_file.name,
            r"^tenants/\d+/invoices/pdf/2024/factuur-MF-2024-0001-[0-9a-f]{32}\.pdf$",
        )

    def test_skip_when_file_missing_on_disk(self) -> None:
        invoice = _make_invoice(self.tenant, invoice_number="MF-2026-0005")
        ghost_name = f"tenants/{self.tenant.pk}/invoices/pdf/2026/factuur-MF-2026-0005.pdf"
        invoice.pdf_file.name = ghost_name
        invoice.save(update_fields=["pdf_file"])

        out = StringIO()
        call_command("rename_invoice_pdfs_uuid", stdout=out)

        invoice.refresh_from_db()
        self.assertEqual(invoice.pdf_file.name, ghost_name)
        self.assertIn("missing", out.getvalue().lower())

    def test_skips_empty_pdf_file(self) -> None:
        _make_invoice(self.tenant, invoice_number="MF-2026-0006")
        invoice_with_pdf = _make_invoice(self.tenant, invoice_number="MF-2026-0007")
        _save_pdf_default(invoice_with_pdf, "factuur-MF-2026-0007.pdf")

        call_command("rename_invoice_pdfs_uuid", stdout=StringIO())

        invoice_with_pdf.refresh_from_db()
        self.assertRegex(invoice_with_pdf.pdf_file.name, r"-[0-9a-f]{32}\.pdf$")

    def test_idempotent_second_run_is_noop(self) -> None:
        invoice = _make_invoice(self.tenant, invoice_number="MF-2026-0008")
        _save_pdf_default(invoice, "factuur-MF-2026-0008.pdf")

        call_command("rename_invoice_pdfs_uuid", stdout=StringIO())
        invoice.refresh_from_db()
        name_after_first = invoice.pdf_file.name

        out = StringIO()
        call_command("rename_invoice_pdfs_uuid", stdout=out)
        invoice.refresh_from_db()

        self.assertEqual(invoice.pdf_file.name, name_after_first)
        self.assertIn("0 renamed", out.getvalue())

    def test_idempotency_regex_matches_credit_too(self) -> None:
        invoice = _make_invoice(self.tenant, invoice_number="MF-2026-0010", is_credit=True)
        _save_pdf_default(
            invoice, "creditfactuur-MF-2026-0010-abcdef1234567890abcdef1234567890.pdf"
        )
        original_name = invoice.pdf_file.name

        call_command("rename_invoice_pdfs_uuid", stdout=StringIO())

        invoice.refresh_from_db()
        self.assertEqual(invoice.pdf_file.name, original_name)


class RenameInvoicePdfsUuidTenantIsolationTests(TempMediaMixin, TwoTenantTestCase):
    """Cross-tenant isolation."""

    def test_tenant_id_filter(self) -> None:
        own_invoice = _make_invoice(self.tenant, invoice_number="MF-2026-0011")
        _save_pdf_default(own_invoice, "factuur-MF-2026-0011.pdf")

        other_invoice = _make_invoice(self.other_tenant, invoice_number="MF-2026-0012")
        _save_pdf_default(other_invoice, "factuur-MF-2026-0012.pdf")
        other_name_before = other_invoice.pdf_file.name

        call_command(
            "rename_invoice_pdfs_uuid",
            "--tenant-id",
            str(self.tenant.pk),
            stdout=StringIO(),
        )

        own_invoice.refresh_from_db()
        other_invoice.refresh_from_db()

        self.assertRegex(own_invoice.pdf_file.name, r"-[0-9a-f]{32}\.pdf$")
        self.assertEqual(other_invoice.pdf_file.name, other_name_before)
