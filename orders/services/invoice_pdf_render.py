"""Factuur-PDF opmaken onder de opgeslagen documenttaal (COMMIT_65).

De taal van een factuur ligt vast bij het aanmaken (`Invoice.language`, COMMIT_62). Een
nieuwe render activeert precies die taal, alleen rond het opbouwen en tekenen, en zet de
vorige taal altijd terug, ook na een fout (`translation.override`). Een factuur met een
opgeslagen PDF wordt nooit opnieuw gerenderd door deze helper: de aanroepers vragen alleen
een render aan als er nog geen bestand is, zodat de definitieve PDF hetzelfde bestand
blijft. Bedragen, btw, nummering en bestandsnamen hangen hier niet van af.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from django.utils import translation

from core.language_policy import normalize_language
from orders.models import Invoice


@contextmanager
def documenttaal(invoice: Invoice) -> Iterator[str]:
    """Activeer de documenttaal van `invoice` binnen het blok; herstelt altijd."""
    taal = normalize_language(invoice.language) or "nl"
    with translation.override(taal):
        yield taal


def render_invoice_pdf(invoice: Invoice) -> bytes:
    """PDF-bytes van een factuur of creditfactuur in haar eigen documenttaal.

    Waarheids-contract: schrijft niets; de aanroeper bewaart het bestand (UUID-naam via
    `make_pdf_filename`). De context krijgt `document_language`, zodat de renderer en
    tests zien in welke taal het document werd opgemaakt.
    """
    # audit: geen gebruikersactie - rendert alleen, de aanroeper logt het versturen of opslaan.
    from orders.invoice_context import build_invoice_context
    from orders.pdf.invoice_reportlab import generate_invoice_pdf

    with documenttaal(invoice) as taal:
        context = build_invoice_context(invoice)
        context["document_language"] = taal
        return generate_invoice_pdf(context)
