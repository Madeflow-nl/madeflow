"""De kassatelling als PDF: het bewijsstuk van een telling.

Niet alleen de totalen maar alle vijftien coupures met hun aantal, want het bewijs
van een telling is hoeveel briefjes er lagen. Alle bedragen komen 1-op-1 uit de
bevroren velden van het `Kastelling`-record; er wordt hier niets herberekend.

Vrije tekst (de reden, de bakkerijnaam) gaat door `para_text()`: `Paragraph`
interpreteert een mini-XML-dialect, en een reden als "wisselgeld <5 euro te
weinig" zou de PDF-generatie laten crashen. Zie `orders/pdf/_escape.py` en R4 in
`docs/audit/REDTEAM_2026-08-19.md`.

De PDF wordt nooit opgeslagen. Hij is altijd opnieuw te maken uit het model, dus
er is geen media-bestand en dus ook geen `make_pdf_filename()` nodig (die hoort bij
PDF's die permanent op tenant-media staan, zoals facturen en credit-notes).
"""

from __future__ import annotations

from io import BytesIO
from typing import TYPE_CHECKING

from django.utils import translation
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from kassa.forms_kastelling import COUPURE_LABELS
from kassa.models import COUPURE_SLEUTELS
from kassa.services.kastelling_bedragen import coupures_naar_euro
from orders.pdf._escape import para_text
from orders.pdf.shared import PDFColors, load_colors

if TYPE_CHECKING:
    from decimal import Decimal

    from core.models import Tenant
    from kassa.models import Kastelling


def _euro(bedrag: Decimal) -> str:
    """Een bedrag in NL-notatie: duizendtallen op een punt, centen achter een komma."""
    return f"\u20ac {bedrag:,.2f}".replace(",", "~").replace(".", ",").replace("~", ".")


def genereer_kastelling_pdf(telling: Kastelling, tenant: Tenant, *, language: str) -> bytes:
    """Bouw de PDF van een vastgelegde telling en geef de bytes terug.

    Waarheids-contract: elk bedrag in deze PDF staat letterlijk zo in het
    `Kastelling`-record. De enige rekenstap is de coupure maal haar waarde, en die
    loopt via dezelfde `coupures_naar_euro` als het scherm en de service.

    `language` is expliciet (COMMIT_85): de telling is een gedeeld bewijsstuk van de
    bakkerij en print in de tenantstandaard, niet in de taal van wie hem opent. De
    actieve taal van het request wordt daarna hersteld; bedragen veranderen nooit.
    """
    with translation.override(language):
        return _genereer_kastelling_pdf(telling, tenant)


def _genereer_kastelling_pdf(telling: Kastelling, tenant: Tenant) -> bytes:
    kleuren = load_colors(tenant)
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title="Kassatelling",
    )
    # Leading expliciet: zonder regelhoogte schuiven de kop en de ondertitel
    # over elkaar heen.
    kop = ParagraphStyle(
        "KastellingKop",
        fontName="Helvetica-Bold",
        fontSize=15,
        leading=19,
        spaceAfter=3,
        textColor=kleuren.text_accent,
    )
    sub = ParagraphStyle(
        "KastellingSub",
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor=kleuren.text_light,
    )
    sectie = ParagraphStyle(
        "KastellingSectie",
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=14,
        spaceBefore=6,
        spaceAfter=4,
        textColor=kleuren.text_accent,
    )

    periode = f"{telling.periode_start:%d-%m-%Y} tot en met {telling.periode_eind:%d-%m-%Y}"
    verhaal = [
        Paragraph(f"Kassatelling {para_text(tenant.name)}", kop),
        Paragraph(
            f"Periode {periode}, geteld op {telling.geteld_op:%d-%m-%Y om %H:%M}.",
            sub,
        ),
        Spacer(1, 6 * mm),
        Paragraph("Wat er in de la lag", sectie),
        _coupure_tabel(telling, kleuren),
        Spacer(1, 6 * mm),
        Paragraph("Klopte het met de kassa?", sectie),
        _vergelijking_tabel(telling, kleuren),
    ]
    if telling.reden:
        verhaal.append(Spacer(1, 4 * mm))
        verhaal.append(Paragraph("Reden voor het verschil", sectie))
        verhaal.append(Paragraph(para_text(telling.reden), sub))

    doc.build(verhaal)
    return buffer.getvalue()


def _tabel_stijl(kleuren: PDFColors, laatste_vet: bool = True) -> TableStyle:
    """Gedeelde opmaak: bedragen rechts, een lijn onder elke rij."""
    opdrachten: list[tuple[object, ...]] = [
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("TEXTCOLOR", (0, 0), (-1, -1), kleuren.text),
        ("LINEBELOW", (0, 0), (-1, -2), 0.25, kleuren.border_light),
    ]
    if laatste_vet:
        opdrachten.append(("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"))
        opdrachten.append(("LINEABOVE", (0, -1), (-1, -1), 0.75, kleuren.border))
        opdrachten.append(("TEXTCOLOR", (0, -1), (-1, -1), kleuren.text_accent))
    return TableStyle(opdrachten)


def _coupure_tabel(telling: Kastelling, kleuren: PDFColors) -> Table:
    """Alle vijftien coupures met aantal en regelbedrag, plus het totaal."""
    rijen: list[list[str]] = []
    for sleutel in COUPURE_SLEUTELS:
        aantal = int(telling.coupures.get(sleutel, 0) or 0)
        rijen.append(
            [
                COUPURE_LABELS[sleutel],
                str(aantal),
                _euro(coupures_naar_euro({sleutel: aantal})),
            ]
        )
    rijen.append(["Totaal geteld", "", _euro(telling.totaal_geteld)])
    tabel = Table(rijen, colWidths=[105 * mm, 25 * mm, 44 * mm])
    tabel.setStyle(_tabel_stijl(kleuren))
    return tabel


def _vergelijking_tabel(telling: Kastelling, kleuren: PDFColors) -> Table:
    """Het staffeltje van startbedrag tot restbedrag, uit de bevroren velden."""
    rijen = [
        ["Startbedrag", _euro(telling.startbedrag)],
        ["Contant binnengekomen volgens MadeFlow", _euro(telling.systeem_kasgeld)],
        ["Verwacht in de la", _euro(telling.verwacht_in_la)],
        ["Werkelijk geteld", _euro(telling.totaal_geteld)],
        ["Verschil", _euro(telling.verschil)],
        ["Naar de bank gebracht", _euro(telling.bankafdracht)],
        ["Restbedrag", _euro(telling.restbedrag)],
    ]
    tabel = Table(rijen, colWidths=[130 * mm, 44 * mm])
    tabel.setStyle(_tabel_stijl(kleuren))
    return tabel
