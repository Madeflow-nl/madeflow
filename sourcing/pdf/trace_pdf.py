"""Trace-export naar PDF (sourcing C10c).

Het recall-/herleidbaarheidsdocument voor de SKAL-inspecteur: één PDF per trace-richting
(terug = product + bakdag -> betrokken leveringen; vooruit = levering -> geraakte
producten). Gebruikt dezelfde reportlab-infra + huisfonts als de massabalans-PDF
(``orders/pdf/fonts.py``), zodat het bij de rest van de app-export past.

De bouwers consumeren de **display-dicts** van ``views_trace`` (``_terug_display`` /
``_vooruit_display``): de NL-formattering (datums, kg/g, vensterlabels) gebeurt daar al,
dus de PDF toont gegarandeerd dezelfde cijfers/teksten als het scherm - de inspecteur mag
scherm en document naast elkaar leggen (één formatteer-bron).

Read-only en klok-vrij: de caller (view) geeft de ``gegenereerd``-tekst mee.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

# Kolombreedtes (pt) voor staand A4 (bruikbare breedte ~523pt bij marges 36).
_TERUG_COLS = [92, 150, 119, 76, 86]  # datum, leverancier, traceercode, hoeveelheid, rol
_VOORUIT_COLS = [430, 93]  # product, aantal


def build_trace_terug_pdf(display: dict[str, Any], *, bakkerij: str, gegenereerd: str) -> bytes:
    """Bouw het trace-terug-rapport (product + bakdag -> leveringen) als PDF-bytes."""
    from reportlab.platypus import Paragraph, Spacer

    styles = _styles()
    story: list[object] = [
        Paragraph("Trace terug - SKAL / herleidbaarheid", styles["titel"]),
        Paragraph(f"Bakkerij: {bakkerij}", styles["sub"]),
        Paragraph(f"Product: {display['product_naam']}", styles["sub"]),
        Paragraph(f"Bakdag: {display['bakdag']}", styles["sub"]),
        Paragraph(f"Gegenereerd: {gegenereerd}", styles["sub"]),
        Spacer(1, 14),
    ]

    ingredienten = display["ingredienten"]
    if not ingredienten:
        story.append(Paragraph("Dit product heeft geen doorrekenbaar recept.", styles["sub"]))
        return _build(story, title="Trace terug")

    for ing in ingredienten:
        story.extend(_terug_ingredient_blok(ing, styles))

    story.append(Spacer(1, 8))
    story.append(
        Paragraph(
            "Koppeling op leveringsdatum (FIFO-aanname), geen kilo-per-lot. Per biologisch "
            "ingredient staat de dekkende levering (laatste op of voor de bakdag) plus de vorige "
            "- oude voorraad kan doorlopen, dus bij een recall liever een lot te veel tonen dan "
            "een missen. Bewaar dit overzicht samen met je inkoopfacturen.",
            styles["noot"],
        )
    )
    return _build(story, title="Trace terug")


def build_trace_vooruit_pdf(display: dict[str, Any], *, bakkerij: str, gegenereerd: str) -> bytes:
    """Bouw het trace-vooruit-rapport (levering -> geraakte producten) als PDF-bytes."""
    from reportlab.platypus import Paragraph, Spacer

    styles = _styles()
    leverancier = display["leverancier"] or "Onbekende leverancier"
    levering_regel = f"Levering: {display['leveringsdatum']} - {leverancier}"
    if display["traceercode"]:
        levering_regel += f" - {display['traceercode']}"

    story: list[object] = [
        Paragraph("Trace vooruit - SKAL / herleidbaarheid (recall)", styles["titel"]),
        Paragraph(f"Bakkerij: {bakkerij}", styles["sub"]),
        Paragraph(levering_regel, styles["sub"]),
        Paragraph(f"Gegenereerd: {gegenereerd}", styles["sub"]),
        Spacer(1, 14),
    ]

    ingredienten = display["ingredienten"]
    if not ingredienten:
        story.append(
            Paragraph(
                "Deze levering heeft geen gekoppelde biologische ingredienten.", styles["sub"]
            )
        )
        return _build(story, title="Trace vooruit")

    for ing in ingredienten:
        story.extend(_vooruit_ingredient_blok(ing, styles))

    story.append(Spacer(1, 8))
    story.append(
        Paragraph(
            "Het venster loopt van de leveringsdatum tot de eerstvolgende levering van hetzelfde "
            "ingredient (FIFO-aanname). Bij een recall op deze levering zijn de bovenstaande "
            "producten in het genoemde venster mogelijk betrokken - gebruik deze lijst voor SKAL "
            "of je klantcommunicatie.",
            styles["noot"],
        )
    )
    return _build(story, title="Trace vooruit")


def _terug_ingredient_blok(ing: dict[str, Any], styles: dict[str, Any]) -> list[object]:
    """Eén ingredient-blok voor trace terug: kop + leveringen-tabel of een nette tekst."""
    from reportlab.platypus import Paragraph, Spacer, Table

    label = "biologisch - SKAL" if ing["is_organic"] else "niet-biologisch"
    blok: list[object] = [
        Paragraph(
            f"<b>{ing['naam']}</b> &nbsp; {ing['hoeveelheid']} &nbsp; ({label})", styles["ing"]
        )
    ]

    if not ing["is_organic"]:
        blok.append(Paragraph("Geen SKAL-leveringen (niet-biologisch ingredient).", styles["leeg"]))
        blok.append(Spacer(1, 10))
        return blok

    leveringen = ing["leveringen"]
    if not leveringen:
        blok.append(
            Paragraph(
                "Geen bevestigde levering van dit ingredient op of voor de bakdag.", styles["leeg"]
            )
        )
        blok.append(Spacer(1, 10))
        return blok

    rows = [["Leveringsdatum", "Leverancier", "Traceercode", "Hoeveelheid", "Rol"]]
    for lev in leveringen:
        rows.append(
            [
                lev["datum"],
                lev["leverancier"] or "Onbekend",
                lev["traceercode"] or "-",
                lev["hoeveelheid"] or "-",
                "Dekkende levering" if lev["dekt_bakdag"] else "Vorige (kan doorlopen)",
            ]
        )
    table = Table(rows, colWidths=_TERUG_COLS, repeatRows=1)
    table.setStyle(_table_style())
    blok.append(table)
    blok.append(Spacer(1, 12))
    return blok


def _vooruit_ingredient_blok(ing: dict[str, Any], styles: dict[str, Any]) -> list[object]:
    """Eén ingredient-blok voor trace vooruit: kop + venster + producten-tabel of tekst."""
    from reportlab.platypus import Paragraph, Spacer, Table

    blok: list[object] = [
        Paragraph(f"<b>{ing['naam']}</b> &nbsp; venster: {ing['venster']}", styles["ing"])
    ]

    producten = ing["producten"]
    if not producten:
        blok.append(
            Paragraph("Geen producten met dit ingredient gemaakt in dit venster.", styles["leeg"])
        )
        blok.append(Spacer(1, 10))
        return blok

    rows = [["Product", "Aantal"]]
    rows.extend([p["naam"], f"{p['aantal']}x"] for p in producten)
    table = Table(rows, colWidths=_VOORUIT_COLS, repeatRows=1)
    table.setStyle(_table_style())
    blok.append(table)
    blok.append(Spacer(1, 12))
    return blok


def _styles() -> dict[str, Any]:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet

    from orders.pdf.fonts import FONT, FONT_BOLD

    base = getSampleStyleSheet()
    return {
        "titel": ParagraphStyle(
            "TrTitel",
            parent=base["Title"],
            fontName=FONT_BOLD,
            fontSize=18,
            spaceAfter=4,
            alignment=TA_LEFT,
        ),
        "sub": ParagraphStyle(
            "TrSub", parent=base["Normal"], fontName=FONT, fontSize=10, leading=14
        ),
        "ing": ParagraphStyle(
            "TrIng",
            parent=base["Normal"],
            fontName=FONT,
            fontSize=11,
            leading=15,
            spaceAfter=4,
        ),
        "leeg": ParagraphStyle(
            "TrLeeg",
            parent=base["Normal"],
            fontName=FONT,
            fontSize=9,
            leading=13,
            textColor=colors.HexColor("#9a8d7e"),
        ),
        "noot": ParagraphStyle(
            "TrNoot",
            parent=base["Normal"],
            fontName=FONT,
            fontSize=8,
            leading=11,
            textColor=colors.HexColor("#6b5e4f"),
        ),
    }


def _table_style() -> Any:
    from reportlab.lib import colors
    from reportlab.platypus import TableStyle

    from orders.pdf.fonts import FONT, FONT_SEMIBOLD

    return TableStyle(
        [
            ("FONTNAME", (0, 0), (-1, 0), FONT_SEMIBOLD),
            ("FONTNAME", (0, 1), (-1, -1), FONT),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3efe6")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#2a241c")),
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


def _build(story: list[object], *, title: str) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=36,
        rightMargin=36,
        topMargin=42,
        bottomMargin=42,
        title=title,
    )
    doc.build(story)
    value = buffer.getvalue()
    buffer.close()
    return value
