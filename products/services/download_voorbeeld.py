"""Voorbeeld van een receptblad: een plaatje van de bovenkant van pagina 1.

De recept-mail toont het onder "Zo ziet het blad eruit" (docs/features/digitale-download.md).
Gemaakt bij het uploaden van de pdf. Geen extra databaseveld: net als de kleine
productfoto's (``thumbnails``) volgt de naam uit de naam van de pdf, die altijd
onraadbaar en nieuw is, dus het voorbeeld ververst vanzelf:

    tenants/1/products/downloads/download-<uuid>.pdf
    tenants/1/products/downloads/download-<uuid>-voorbeeld.jpg

Mislukt het maken, dan heeft de mail gewoon geen voorbeeld; de pdf blijft geldig.

Een nieuwe pdf vervangt de oude: ``ruim_oude_download_op`` haalt de oude pdf en het
oude voorbeeld weg (besluit 15 okt 2026). De bijlage in eerder verstuurde
mails blijft werken; hun downloadknop wijst dan naar een bestand dat weg is.
"""

from __future__ import annotations

import io
import posixpath

from django.core.files.base import ContentFile

from core.logging import get_logger
from products.models import Product

logger = get_logger(__name__)

BREEDTE = 1000  # px; ruim genoeg voor een mail van 536 px op een scherm met 2x
DEEL_VAN_PAGINA = 0.5  # de bovenste helft: titel, kerngetallen en de eerste stap


def voorbeeld_naam(pdf_naam: str) -> str:
    """Storage-naam van het voorbeeld naast de pdf."""
    stam, _ext = posixpath.splitext(pdf_naam)
    return f"{stam}-voorbeeld.jpg"


def maak_download_voorbeeld(product: Product) -> bool:
    """Maak het voorbeeld van pagina 1 van de pdf van dit product; ``True`` als het lukte.

    Contract: no-op (``False``) zonder pdf. Fail-soft: een pdf die niet te
    renderen is wordt gelogd en levert geen voorbeeld op, nooit een fout naar
    de bakker. Overschrijft een bestaand voorbeeld met dezelfde naam.
    """
    # audit: geen gebruikersactie - bijproduct van de upload, die logt de view al
    if not product.download_bestand:
        return False
    import pypdfium2 as pdfium

    try:
        bestand = product.download_bestand
        bestand.open("rb")
        try:
            data = bestand.read()
        finally:
            bestand.close()
        pdf = pdfium.PdfDocument(data)
        try:
            pagina = pdf[0]
            schaal = BREEDTE / pagina.get_width()
            beeld = pagina.render(scale=schaal).to_pil().convert("RGB")
        finally:
            pdf.close()
        breedte, hoogte = beeld.size
        beeld = beeld.crop((0, 0, breedte, int(hoogte * DEEL_VAN_PAGINA)))
        uit = io.BytesIO()
        beeld.save(uit, format="JPEG", quality=82, optimize=True)
    except Exception:
        logger.exception("download_voorbeeld_mislukt", product_id=product.pk)
        return False
    storage = product.download_bestand.storage
    naam = voorbeeld_naam(product.download_bestand.name)
    if storage.exists(naam):
        storage.delete(naam)
    storage.save(naam, ContentFile(uit.getvalue()))
    return True


def ruim_oude_download_op(product: Product, oude_naam: str) -> None:
    """Verwijder de vorige pdf en zijn voorbeeld nadat de pdf van *product* is vervangen of gewist.

    Contract: no-op zonder oude naam of als de naam niet veranderde. Laat het
    bestand staan als een ander product van de tenant het nog gebruikt. Fail-soft:
    een fout bij het verwijderen wordt gelogd, de upload zelf is al gelukt.
    """
    # audit: geen gebruikersactie - bijproduct van de upload, die logt de view al
    if not oude_naam or oude_naam == (product.download_bestand.name or ""):
        return
    if (
        Product.objects.for_tenant(product.tenant)
        .filter(download_bestand=oude_naam)
        .exclude(pk=product.pk)
        .exists()
    ):
        return
    storage = product.download_bestand.storage
    for naam in (oude_naam, voorbeeld_naam(oude_naam)):
        try:
            if storage.exists(naam):
                storage.delete(naam)
        except Exception:
            logger.exception("oude_download_niet_verwijderd", product_id=product.pk)


def download_voorbeeld_url(product: Product) -> str:
    """Url van het voorbeeld (zoals de storage hem geeft), of ``""`` als het er niet is."""
    if not product.download_bestand:
        return ""
    storage = product.download_bestand.storage
    naam = voorbeeld_naam(product.download_bestand.name)
    return str(storage.url(naam)) if storage.exists(naam) else ""
