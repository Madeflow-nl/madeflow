"""De pdf van een factuur of creditnota als document bij de verkoopboeking in SnelStart.

Vorm (leesproef 30 nov 2026, zie PLAN_SNELSTART_PDF_EN_TERUGLEZEN):
- ``POST documenten/Verkoopboekingen`` met ``content`` (base64), ``fileName`` en
  ``parentIdentifier`` (het id van de verkoopboeking). ``parentObjectIdentifier`` geeft een 400
  zonder tekst;
- opzoeken: ``GET documenten/Verkoopboekingen/<id verkoopboeking>`` geeft de documenten met
  ``fileName``, zonder inhoud. Dezelfde naam erbij is klaar, dus nooit dubbel.

De naam in SnelStart heeft geen geheim achtervoegsel zoals het bestand in MadeFlow: daar is het
achtervoegsel de enige drempel voor de mediamap, en die hoort niet in een andere administratie.
Een factuur waar MadeFlow geen pdf van kan maken (geen bestelling), slaat de pdf over.
"""

from __future__ import annotations

import base64
import logging
from typing import TYPE_CHECKING, Any

from core.exceptions import AccountingSyncError, InvoiceValidationError
from orders.services.providers.snelstart_invoices import _request

if TYPE_CHECKING:
    from orders.models import Invoice

logger = logging.getLogger(__name__)

DOCUMENTS = "documenten/Verkoopboekingen"


def file_name(invoice: Invoice) -> str:
    prefix = "creditfactuur" if invoice.is_credit_note else "factuur"
    return f"{prefix}-{invoice.invoice_number}.pdf"


def _pdf(invoice: Invoice) -> bytes | None:
    """De pdf van MadeFlow; ontbreekt hij, dan nu gemaakt en bewaard. None: niet te maken."""
    if not invoice.has_pdf:
        from orders.services.invoice_email import _ensure_pdf

        try:
            _ensure_pdf(invoice)
        except InvoiceValidationError:
            logger.warning("snelstart_pdf_skipped", extra={"invoice": invoice.invoice_number})
            return None
    with invoice.pdf_file.open("rb") as handle:
        return bytes(handle.read())


def find_document(config: Any, sales_entry_id: str, name: str) -> str:
    """Het id als dit document al aan de verkoopboeking hangt, anders ''."""
    resp = _request(config, "GET", f"{DOCUMENTS}/{sales_entry_id}")
    if resp.status_code != 200:
        raise AccountingSyncError(f"SnelStart: documenten opzoeken mislukt ({resp.status_code})")
    try:
        found = [d for d in resp.json() or [] if str(d.get("fileName") or "") == name]
    except (ValueError, TypeError, AttributeError) as exc:
        raise AccountingSyncError("SnelStart gaf bij documenten geen leesbare lijst") from exc
    return str(found[0].get("id") or "") if found else ""


def attach_pdf(config: Any, invoice: Invoice, sales_entry_id: str) -> str:
    """Hang de pdf aan de verkoopboeking. Geeft het document-id, of '' als er geen pdf is."""
    if not sales_entry_id:
        raise AccountingSyncError("SnelStart: pdf zonder verkoopboeking kan niet.")
    content = _pdf(invoice)
    if content is None:
        return ""
    name = file_name(invoice)
    existing = find_document(config, sales_entry_id, name)
    if existing:
        return existing
    body = {
        "content": base64.b64encode(content).decode("ascii"),
        "fileName": name,
        "parentIdentifier": sales_entry_id,
    }
    resp = _request(config, "POST", DOCUMENTS, json=body)
    if resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"SnelStart: pdf bij {invoice.invoice_number} mislukt ({resp.status_code}): "
            f"{(resp.text or '')[:300]}"
        )
    return str((resp.json() or {}).get("id") or "")


def push_with_pdf(config: Any, export: dict[str, Any], reference: str) -> str:
    """Na de verkoopboeking (nieuw of teruggevonden) de pdf erbij; geeft de referentie terug.

    Mislukt de pdf, dan volgt een fout: de factuur gaat op mislukt en de volgende poging vindt
    de verkoopboeking terug (nooit dubbel) en probeert alleen de pdf opnieuw.
    """
    from orders.models import Invoice

    invoice = Invoice.objects.filter(
        tenant_id=config.tenant_id, invoice_number=export.get("invoice_number")
    ).first()
    if invoice is not None:
        attach_pdf(config, invoice, reference)
    return reference
