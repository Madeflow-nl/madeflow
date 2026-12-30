"""De factuur-pdf als document bij de verkoopboeking in Exact Online (COMMIT_11).

Vorm (proef 30 nov 2026 op de testadministratie): ``documents/Documents`` met ``Type`` 10
(verkoopfactuur), de klant en ``FinancialTransactionEntryID`` = het ``EntryID`` van de
verkoopboeking; daarna ``documents/DocumentAttachments`` met de pdf in base64. Exact vindt het
document terug via een filter op ``FinancialTransactionEntryID``; zo maakt een herkansing geen
tweede document.

Volgorde: eerst de boeking, dan het document. Een mislukt document laat de boeking geslaagd;
de factuur krijgt alleen een regel in het activiteitenlog ("pdf niet meegestuurd").
"""

from __future__ import annotations

import base64
from typing import Any

from core.logging import get_logger
from core.services.activity_log import log_activity
from orders.models import Invoice
from orders.services.providers import exact_client as client

logger = get_logger(__name__)

DOCUMENTS = "documents/Documents"
ATTACHMENTS = "documents/DocumentAttachments"
TYPE_SALES_INVOICE = 10
MAX_PDF_BYTES = 10 * 1024 * 1024


class PdfNotSent(Exception):
    """De pdf ging niet mee; de reden is voor de bakker leesbaar."""


def _existing_document(config: Any, entry_id: str) -> str:
    rows = client.get_rows(
        config,
        f"{DOCUMENTS}?$select=ID,Type"
        f"&$filter=FinancialTransactionEntryID eq guid'{entry_id}' and Type eq {TYPE_SALES_INVOICE}",
    )
    return str(rows[0].get("ID") or "") if rows else ""


def _pdf_bytes(invoice: Invoice) -> bytes:
    if not invoice.has_pdf:
        raise PdfNotSent("de factuur heeft nog geen pdf")
    if invoice.pdf_file.size > MAX_PDF_BYTES:
        raise PdfNotSent("de pdf is groter dan 10 MB")
    with invoice.pdf_file.open("rb") as handle:
        data: bytes = handle.read()
    if not data:
        raise PdfNotSent("de pdf is leeg")
    return data


def attach_invoice_pdf(config: Any, invoice: Invoice, entry_id: str, account_id: str) -> str:
    """Hang de pdf als document aan de boeking en geef het document-id terug.

    Staat er al een verkoopfactuur-document bij deze boeking, dan is dat het antwoord. Mislukt
    de bijlage, dan gaat het lege document weer weg.
    """
    if invoice.tenant_id != config.tenant_id:
        raise PdfNotSent("de factuur hoort niet bij deze koppeling")
    existing = _existing_document(config, entry_id)
    if existing:
        return existing
    data = _pdf_bytes(invoice)
    document_id = client.post(
        config,
        DOCUMENTS,
        {
            "Subject": f"Factuur {invoice.invoice_number}",
            "Type": TYPE_SALES_INVOICE,
            "Account": account_id,
            "FinancialTransactionEntryID": entry_id,
        },
    )
    try:
        client.post(
            config,
            ATTACHMENTS,
            {
                "Document": document_id,
                "FileName": f"{invoice.invoice_number}.pdf",
                "Attachment": base64.b64encode(data).decode("ascii"),
            },
        )
    except Exception:
        try:
            client.delete(config, f"{DOCUMENTS}(guid'{document_id}')")
        except Exception:
            logger.exception("exact_document_cleanup_failed")
        raise
    return document_id


def attach_after_booking(config: Any, invoice_number: str, entry_id: str, account_id: str) -> None:
    """Na een geslaagde boeking: probeer de pdf mee te sturen. Faalt nooit naar buiten."""
    invoice = Invoice.objects.filter(
        tenant_id=config.tenant_id, invoice_number=invoice_number
    ).first()
    if invoice is None:
        return
    try:
        attach_invoice_pdf(config, invoice, entry_id, account_id)
    except Exception as exc:
        reason = str(exc) if isinstance(exc, PdfNotSent) else "Exact weigerde het document"
        logger.warning("exact_invoice_pdf_not_sent", extra={"invoice_id": invoice.pk})
        log_activity(
            tenant=invoice.tenant,
            actor=None,
            action="accounting_pdf_not_sent",
            target_type="invoice",
            target_id=invoice.pk,
            target_label=invoice.invoice_number,
            changes={"reden": f"pdf niet meegestuurd: {reason}"},
        )
