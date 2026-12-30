"""One-shot rename of existing invoice PDFs to add a UUID suffix.

Hernoemt bestaande factuur- en creditfactuur-PDFs op disk + in de DB,
zodat hun on-disk filename onraadbaar wordt. Nieuwe PDFs krijgen al een
volledige 32-hex UUID-suffix; deze command dekt de installed base, inclusief
legacy 8-hex bestanden (32-bit, te zwak) die naar de volle suffix worden
ge-upgrade.

Per-invoice atomic: read content -> storage.save(target_path) -> DB-update
in transaction -> delete old file. Year-directory wordt behouden door
storage rechtstreeks aan te spreken (niet via pdf_file.save dat anders de
upload_to callable triggert en bestanden naar het huidige jaar verplaatst).

Idempotent: basenames die al de volle 32-hex UUID-suffix dragen worden
geskipt, dus herhaalde runs zijn no-ops. Legacy 8-hex bestanden matchen
bewust NIET, zodat ze juist ge-upgrade worden naar de volle suffix.

Aanroep:
    python manage.py rename_invoice_pdfs_uuid                # alle tenants
    python manage.py rename_invoice_pdfs_uuid --tenant-id 1  # één tenant
    python manage.py rename_invoice_pdfs_uuid --dry-run      # alleen rapporteren
"""

from __future__ import annotations

import os
import re
from typing import Any

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction

from core.logging import get_logger
from orders.models import Invoice
from orders.services.invoice_pdf_naming import make_pdf_filename

logger = get_logger(__name__)

# Alleen de volle 32-hex suffix telt als "klaar". Legacy 8-hex bestanden matchen
# bewust niet, zodat een nieuwe run ze upgradet naar 128-bit entropie.
UUID_SUFFIX_RE = re.compile(r"-[0-9a-f]{32}\.pdf$")


class Command(BaseCommand):
    help = "Rename existing invoice PDFs to add an unguessable UUID suffix."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be renamed without modifying disk or DB.",
        )
        parser.add_argument(
            "--tenant-id",
            type=int,
            default=None,
            help="Restrict the rename to a single tenant (for staged rollout).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        tenant_id: int | None = options["tenant_id"]

        queryset = Invoice.objects.exclude(pdf_file="").filter(pdf_file__isnull=False)
        if tenant_id is not None:
            queryset = queryset.filter(tenant_id=tenant_id)

        renamed = 0
        skipped_already_uuid = 0
        skipped_missing = 0
        failed = 0
        label = "[DRY RUN] " if dry_run else ""

        for invoice in queryset.iterator():
            old_name = invoice.pdf_file.name
            basename = os.path.basename(old_name)

            if UUID_SUFFIX_RE.search(basename):
                skipped_already_uuid += 1
                self.stdout.write(f"{label}Skip (already UUID): {old_name}")
                continue

            file_prefix = "creditfactuur" if invoice.is_credit_note else "factuur"
            new_basename = make_pdf_filename(invoice.invoice_number, prefix=file_prefix)
            parent = os.path.dirname(old_name)
            target_path = os.path.join(parent, new_basename).replace(os.sep, "/")

            if dry_run:
                self.stdout.write(f"[DRY RUN] Would rename: {old_name} -> {target_path}")
                renamed += 1
                continue

            status = self._rename_one(invoice, old_name, target_path)
            if status == "renamed":
                renamed += 1
                self.stdout.write(f"Renamed: {old_name} -> {invoice.pdf_file.name}")
            elif status == "missing":
                skipped_missing += 1
                self.stdout.write(f"Skip (missing on disk): {old_name}")
            else:
                failed += 1

        action = "to rename" if dry_run else "renamed"
        summary = (
            f"{label}Summary: {renamed} {action}, "
            f"{skipped_already_uuid} already UUID, "
            f"{skipped_missing} missing on disk, "
            f"{failed} failed."
        )
        style = self.style.WARNING if failed else self.style.SUCCESS
        self.stdout.write(style(summary))

    def _rename_one(self, invoice: Invoice, old_name: str, target_path: str) -> str:
        storage = invoice.pdf_file.storage

        try:
            with invoice.pdf_file.open("rb") as fh:
                content = fh.read()
        except (FileNotFoundError, OSError):
            logger.warning(
                "rename_invoice_pdfs_missing_on_disk",
                invoice_id=invoice.pk,
                old_name=old_name,
            )
            return "missing"

        try:
            saved_name = storage.save(target_path, ContentFile(content))
        except Exception:
            logger.exception(
                "rename_invoice_pdfs_write_failed",
                invoice_id=invoice.pk,
                target_path=target_path,
            )
            return "failed"

        try:
            with transaction.atomic():
                invoice.pdf_file.name = saved_name
                invoice.save(update_fields=["pdf_file", "updated_at"])
        except Exception:
            try:
                storage.delete(saved_name)
            except OSError:
                logger.exception(
                    "rename_invoice_pdfs_rollback_failed",
                    saved_name=saved_name,
                )
            logger.exception(
                "rename_invoice_pdfs_db_failed",
                invoice_id=invoice.pk,
            )
            return "failed"

        try:
            storage.delete(old_name)
        except OSError:
            logger.warning(
                "rename_invoice_pdfs_orphan_old",
                invoice_id=invoice.pk,
                old_name=old_name,
            )

        return "renamed"
