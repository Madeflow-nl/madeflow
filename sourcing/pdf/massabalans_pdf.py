"""Massabalans-export naar PDF (sourcing C8d).

Een functioneel, printbaar overzicht voor de Skal-inspecteur: titel + bakkerij + periode,
de massabalans-tabel (zelfde cellen als de CSV via ``export_rijen``), en een korte
toelichting onderaan. Gebruikt de reportlab-infra + huisfonts van de orders-PDF's
(``orders/pdf/fonts.py``) zodat het bij de rest van de app-export past.

Read-only en klok-vrij: de caller (view) geeft de ``gegenereerd``-tekst mee.
"""

from __future__ import annotations

from html import escape
from io import BytesIO

from sourcing.services.massabalans import MassabalansRegel
from sourcing.services.massabalans_export import KOLOMMEN, export_rijen
from sourcing.services.versiefouten import versiefout_tekst

# Kolombreedtes (pt) voor liggend A4 (bruikbare breedte ~770pt bij marges 36): sinds de
# beginvoorraad (23 nov 2026) zijn het negen kolommen.
_COL_WIDTHS = [160, 82, 82, 72, 72, 72, 66, 66, 98]


def build_massabalans_pdf(
    regels: list[MassabalansRegel],
    *,
    bakkerij: str,
    periode_label: str,
    gegenereerd: str,
    versiefouten: list[str] | None = None,
) -> bytes:
    """Bouw de massabalans als PDF-bytes (liggend A4, één regel per bio-ingredient)."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from orders.pdf.fonts import FONT, FONT_BOLD, FONT_SEMIBOLD

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=36,
        rightMargin=36,
        topMargin=42,
        bottomMargin=42,
        title="Massabalans",
    )

    base = getSampleStyleSheet()
    titel_stijl = ParagraphStyle(
        "MbTitel",
        parent=base["Title"],
        fontName=FONT_BOLD,
        fontSize=18,
        spaceAfter=4,
        alignment=TA_LEFT,
    )
    sub_stijl = ParagraphStyle(
        "MbSub", parent=base["Normal"], fontName=FONT, fontSize=10, leading=14
    )
    noot_stijl = ParagraphStyle(
        "MbNoot",
        parent=base["Normal"],
        fontName=FONT,
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#6b5e4f"),
    )

    story: list[object] = [
        Paragraph("Massabalans - SKAL / biologisch", titel_stijl),
        Paragraph(f"Bakkerij: {bakkerij}", sub_stijl),
        Paragraph(f"Periode: {periode_label}", sub_stijl),
        Paragraph(f"Gegenereerd: {gegenereerd}", sub_stijl),
        Spacer(1, 14),
    ]
    if versiefouten:
        waarschuwing_stijl = ParagraphStyle(
            "MbWaarschuwing", parent=sub_stijl, textColor=colors.HexColor("#9b2c1f")
        )
        story += [
            Paragraph(escape(versiefout_tekst(versiefouten)), waarschuwing_stijl),
            Spacer(1, 10),
        ]

    if not regels:
        story.append(
            Paragraph("Geen biologische ingredienten of leveringen in deze periode.", sub_stijl)
        )
        doc.build(story)
        return _flush(buffer)

    table_data = [KOLOMMEN, *export_rijen(regels)]
    table = Table(table_data, colWidths=_COL_WIDTHS, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), FONT_SEMIBOLD),
                ("FONTNAME", (0, 1), (-1, -1), FONT),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3efe6")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#2a241c")),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                ("ALIGN", (-1, 0), (-1, -1), "LEFT"),  # Status-kolom links
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LINEBELOW", (0, 0), (-1, 0), 0.75, colors.HexColor("#c9a961")),
                ("LINEBELOW", (0, 1), (-1, -1), 0.4, colors.HexColor("#e2dccf")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#faf8f4")]),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(table)
    story.append(Spacer(1, 16))
    story.append(
        Paragraph(
            "Beginvoorraad = de laatste telling vóór de periode plus wat er sindsdien binnenkwam en "
            "verbruikt werd. Verbruikt = recept x productie (incl. kassa-verkopen). Verwacht = "
            "begin + ingekocht - verbruikt. Drift = de laatste telling min wat de vorige telling liet "
            "verwachten. Meer verbruikt dan er sinds een telling kon zijn = aandachtspunt voor SKAL. "
            "Bewaar dit overzicht samen met je inkoopfacturen.",
            noot_stijl,
        )
    )
    doc.build(story)
    return _flush(buffer)


def _flush(buffer: BytesIO) -> bytes:
    value = buffer.getvalue()
    buffer.close()
    return value
