"""Sectie "Betalen" op de factuur-PDF: één kaart per betaalroute.

Drie even grote kaarten naast elkaar: overmaken (IBAN), iDEAL | Wero en
Bitcoin/Lightning. Een kaart verschijnt alleen als die route echt open staat;
de kaarten houden altijd een derde van de breedte, zodat één of twee kaarten er
net zo uitzien als drie. Eigen module omdat ``invoice_reportlab.py`` al tegen
zijn grootte-budget zit.

Het logo iDEAL | Wero is het overgangsmerk; zodra iDEAL als merk verdwijnt gaat
het naar alleen Wero (vault: factuur-logo-ideal-wero-later-naar-alleen-wero).
"""

from __future__ import annotations

from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _
from django.utils.translation import pgettext
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Image, Paragraph, Spacer, Table, TableStyle

from orders.pdf._escape import para_text
from orders.pdf.fonts import FONT, FONT_SEMIBOLD
from orders.pdf.shared import PDFColors
from orders.pdf.taal import pdf_lange_datum, spatieer

_LOGO_DIR = Path(__file__).resolve().parent.parent.parent / "static" / "img" / "payment"
IDEAL_WERO_LOGO = _LOGO_DIR / "ideal-wero.png"  # 682 x 200
IDEAL_MARK = _LOGO_DIR / "ideal-mark.png"
BITCOIN_LOGO = _LOGO_DIR / "bitcoin-logo.png"  # 960 x 201
BITCOIN_MARK = _LOGO_DIR / "bitcoin-mark.png"

_GAP = 10
_KOP_H = 34
_BODY_H = 118
_ONDER_H = 26
_QR = 84
_ZONDER_PADDING = [
    ("LEFTPADDING", (0, 0), (-1, -1), 0),
    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
    ("TOPPADDING", (0, 0), (-1, -1), 0),
    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
]


def build_pay_section(context: dict[str, Any], width: float, c: PDFColors) -> Table | None:
    """Kop "BETALEN" plus een rij kaarten; None als er geen enkele route is."""
    from orders.pdf.qr import qr_png_bytes_met_logo

    kaart_w = (width - 2 * _GAP) / 3
    kaarten: list[Table] = []

    iban = str(context.get("legal_iban", "") or "").strip()
    if iban:
        kaarten.append(_kaart_overmaken(context, iban, kaart_w, c))

    ideal_url = str(context.get("pay_ideal_url", "") or "")
    if ideal_url:
        kaarten.append(
            _kaart_qr(
                kop=Image(str(IDEAL_WERO_LOGO), width=61.4, height=18),
                qr_png=qr_png_bytes_met_logo(ideal_url, str(IDEAL_MARK)),
                onderschrift=_("Scan met je bankapp"),
                breedte=kaart_w,
                c=c,
            )
        )

    bitcoin_url = str(context.get("pay_bitcoin_url", "") or "")
    if bitcoin_url:
        kaarten.append(
            _kaart_qr(
                kop=Image(str(BITCOIN_LOGO), width=66, height=13.8),
                qr_png=qr_png_bytes_met_logo(bitcoin_url, str(BITCOIN_MARK)),
                onderschrift=_("Bitcoin of Lightning, scan met je wallet"),
                breedte=kaart_w,
                c=c,
            )
        )

    if not kaarten:
        return None

    cellen: list[Any] = []
    kolommen: list[float] = []
    for i, kaart in enumerate(kaarten):
        if i:
            cellen.append("")
            kolommen.append(_GAP)
        cellen.append(kaart)
        kolommen.append(kaart_w)
    rest = width - sum(kolommen)
    if rest > 0:
        cellen.append("")
        kolommen.append(rest)
    rij = Table([cellen], colWidths=kolommen)
    rij.setStyle(TableStyle([*_ZONDER_PADDING, ("VALIGN", (0, 0), (-1, -1), "TOP")]))

    sectie = Table([[_kop(context, width, c)], [rij]], colWidths=[width])
    sectie.setStyle(TableStyle(_ZONDER_PADDING))
    return sectie


def _stijl(c: PDFColors, **kw: Any) -> ParagraphStyle:
    basis: dict[str, Any] = {"fontName": FONT, "fontSize": 8, "leading": 11, "textColor": c.text}
    basis.update(kw)
    return ParagraphStyle("betalen", **basis)


def _kop(context: dict[str, Any], width: float, c: PDFColors) -> Table:
    links = Paragraph(
        spatieer(pgettext("kopje", "Betalen")), _stijl(c, fontSize=7.5, textColor=c.text_accent)
    )
    vervaldatum = context.get("due_date")
    rechts: Any = ""
    if isinstance(vervaldatum, date):
        tekst = pdf_lange_datum(vervaldatum)
        rechts = Paragraph(
            para_text(_("Graag voldoen vóór %(datum)s")) % {"datum": f"<b>{tekst}</b>"},
            _stijl(c, textColor=c.text_light, alignment=TA_RIGHT),
        )
    kop = Table([[links, rechts]], colWidths=[width / 2, width / 2])
    kop.setStyle(TableStyle([*_ZONDER_PADDING, ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    return kop


def _kaart(kop: Any, body: Any, onderschrift: str, breedte: float, c: PDFColors) -> Table:
    onder = Paragraph(
        para_text(onderschrift),
        _stijl(c, fontSize=7.5, leading=10, textColor=c.text_light, alignment=TA_CENTER),
    )
    kaart = Table(
        [[kop], [body], [onder]], colWidths=[breedte], rowHeights=[_KOP_H, _BODY_H, _ONDER_H]
    )
    kaart.setStyle(
        TableStyle(
            [
                *_ZONDER_PADDING,
                ("LEFTPADDING", (0, 0), (-1, -1), 14),
                ("RIGHTPADDING", (0, 0), (-1, -1), 14),
                ("ROUNDEDCORNERS", (12, 12, 12, 12)),
                ("BOX", (0, 0), (-1, -1), 1, c.border),
                ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                ("BACKGROUND", (0, 0), (0, 0), c.background_dark),
                ("LINEBELOW", (0, 0), (0, 0), 1, c.border),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    return kaart


def _kaart_qr(*, kop: Any, qr_png: bytes, onderschrift: str, breedte: float, c: PDFColors) -> Table:
    lijst = Table(
        [[Image(BytesIO(qr_png), width=_QR, height=_QR)]],
        colWidths=[_QR + 12],
        rowHeights=[_QR + 12],
    )
    lijst.setStyle(
        TableStyle(
            [
                *_ZONDER_PADDING,
                ("BOX", (0, 0), (-1, -1), 2, c.accent),
                ("ROUNDEDCORNERS", (8, 8, 8, 8)),
                ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    return _kaart(kop, lijst, onderschrift, breedte, c)


def _kaart_overmaken(context: dict[str, Any], iban: str, breedte: float, c: PDFColors) -> Table:
    from orders.pdf.invoice_reportlab import _fmt_eur

    binnen = breedte - 28
    label = _stijl(c, fontSize=7, textColor=c.text_light)
    rekeningnaam = str(context.get("bank_account_display", "") or "")
    regels = [
        [
            Paragraph("IBAN", label),
            Paragraph(f"<b>{para_text(_groepeer_iban(iban))}</b>", _stijl(c)),
        ],
        [Paragraph(_("T.n.v."), label), Paragraph(para_text(rekeningnaam), _stijl(c))],
        [
            Paragraph(_("Kenmerk"), label),
            Paragraph(f"<b>{para_text(context.get('invoice_number', ''))}</b>", _stijl(c)),
        ],
    ]
    gegevens = Table(regels, colWidths=[40, binnen - 40])
    gegevens.setStyle(
        TableStyle(
            [
                *_ZONDER_PADDING,
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    bedrag = _fmt_eur(str(context.get("te_betalen") or context.get("total_incl_vat", "0")))
    body = Table(
        [
            [Paragraph(_("Te betalen"), label)],
            [
                Paragraph(
                    f"<b>{bedrag}</b>", _stijl(c, fontSize=16, leading=20, textColor=c.text_accent)
                )
            ],
            [Spacer(1, 8)],
            [gegevens],
        ],
        colWidths=[binnen],
    )
    body.setStyle(TableStyle(_ZONDER_PADDING))
    kop = Paragraph(
        _("Overmaken"),
        _stijl(c, fontName=FONT_SEMIBOLD, fontSize=10, leading=13, alignment=TA_CENTER),
    )
    return _kaart(kop, body, _("Vermeld het kenmerk bij je betaling"), breedte, c)


def _groepeer_iban(iban: str) -> str:
    """'NL91ABNA0417164300' -> 'NL91 ABNA 0417 1643 00' (leesbaar overtikken)."""
    kaal = iban.replace(" ", "").upper()
    return " ".join(kaal[i : i + 4] for i in range(0, len(kaal), 4))
