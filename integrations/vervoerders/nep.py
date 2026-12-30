"""NepAdapter: de hele verzendflow zonder vervoerder-account (tests en feature-server).

Extern id en barcode volgen uit de referentie, dus idempotent. Het label is een A6
met grote tekst "NEPLABEL - niet verzenden". ``vertaal_status`` leest dezelfde vorm
als een MyParcel-hook (``status`` als getal, tabel ``myparcel_status``), zodat de
webhook met een curl te testen is zonder account.
"""

from __future__ import annotations

from collections.abc import Mapping
from io import BytesIO
from typing import Any

from reportlab.lib.pagesizes import A6
from reportlab.pdfgen import canvas

from integrations.vervoerders.base import (
    RetourAanvraag,
    Statusvertaling,
    ZendingAanvraag,
    ZendingResultaat,
)
from integrations.vervoerders.myparcel_status import vertaal_myparcel_status

NEP_TRACK_URL = "https://nep-vervoerder.invalid/volg/{barcode}"


def _barcode(referentie: str) -> str:
    return "3SNEP" + "".join(c for c in referentie.upper() if c.isalnum())


class NepAdapter:
    """Vervoerder zonder echte verzending; nooit in productie (registry bewaakt dat)."""

    def maak_zending(self, aanvraag: ZendingAanvraag) -> ZendingResultaat:
        barcode = _barcode(aanvraag.referentie)
        return ZendingResultaat(
            extern_id=f"NEP-{aanvraag.referentie}",
            barcode=barcode,
            track_url=NEP_TRACK_URL.format(barcode=barcode),
        )

    def haal_label(self, extern_id: str, colli: int = 1) -> bytes:
        """Eén A6-pagina per pakket, net als een multi collo-label van MyParcel."""
        buffer = BytesIO()
        pdf = canvas.Canvas(buffer, pagesize=A6)
        breedte, hoogte = A6
        for nummer in range(1, max(colli, 1) + 1):
            pdf.setFont("Helvetica-Bold", 16)
            pdf.drawCentredString(breedte / 2, hoogte / 2 + 20, "NEPLABEL - niet verzenden")
            pdf.setFont("Helvetica", 10)
            pdf.drawCentredString(breedte / 2, hoogte / 2 - 10, extern_id)
            if colli > 1:
                pdf.drawCentredString(breedte / 2, hoogte / 2 - 30, f"pakket {nummer} van {colli}")
            pdf.showPage()
        pdf.save()
        return buffer.getvalue()

    def maak_retour(self, aanvraag: RetourAanvraag) -> ZendingResultaat:
        referentie = f"RETOUR-{aanvraag.parent_extern_id}"
        barcode = _barcode(referentie)
        return ZendingResultaat(
            extern_id=f"NEP-{referentie}",
            barcode=barcode,
            track_url=NEP_TRACK_URL.format(barcode=barcode),
        )

    def vertaal_status(
        self, gebeurtenis: Mapping[str, Any], postcode: str
    ) -> Statusvertaling | None:
        # Zelfde tabel als MyParcel, zodat een curl in MyParcel-vorm werkt zonder account.
        status = vertaal_myparcel_status(int(gebeurtenis.get("status", 0) or 0))
        if status is None:
            return None
        barcode = str(gebeurtenis.get("barcode", ""))
        return Statusvertaling(
            status=status, barcode=barcode, track_url=NEP_TRACK_URL.format(barcode=barcode)
        )

    def controleer_verbinding(self) -> None:
        """Altijd goed: er is geen account om te controleren."""
