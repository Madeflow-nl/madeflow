"""Filename generator voor invoice PDFs met onraadbare UUID-suffix."""

from __future__ import annotations

import uuid


def make_pdf_filename(invoice_number: str, *, prefix: str = "factuur") -> str:
    """Bouw PDF-filename met volledige 32-char hex UUID-suffix (128-bit, onraadbaar).

    Media wordt zonder auth geserveerd; de suffix is de enige horde, dus volle
    entropie i.p.v. 32-bit (een korte 8-hex suffix is met genoeg pogingen te
    enumereren). Het rename_invoice_pdfs_uuid-command upgradet bestaande 8-hex
    bestanden naar deze volle suffix.

    Voorbeeld: make_pdf_filename("2026-001")
        -> "factuur-2026-001-a3f9c2d1deadbeefcafebabe12345678.pdf"
    """
    suffix = uuid.uuid4().hex
    return f"{prefix}-{invoice_number}-{suffix}.pdf"
