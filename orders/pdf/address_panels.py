"""Adres-, afhaalpunt- en opmerkingen-panels voor pakbon/factuur PDF.

Verzorgt de drie gestapelde panels onder de header van een pakbon:
- Contact + afleveradres (2-koloms, mini-label boven kolom)
- Afhaalpunt (optioneel, mini-label boven body)
- Opmerkingen (optioneel, mini-label boven body)

Geextraheerd uit `orders.pdf.shared` zodat shared.py binnen het
file-size-budget van ADR-0001 blijft en de panel-structuur duidelijk los
staat van header/footer-bouwblokken.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext, pgettext
from reportlab.lib.colors import white
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, Table, TableStyle

from orders.pdf._escape import para_lines, para_text
from orders.pdf.fonts import FONT, FONT_BOLD, FONT_SEMIBOLD
from orders.pdf.shared import PDFColors, build_panel


def _newlines_to_br(text: str) -> str:
    """Escape klantvrije tekst en converteer \\n / \\r\\n naar `<br/>` zodat
    Paragraph ze als regelafbrekingen rendert (R4: eerst escapen, dan onze
    eigen markup toevoegen).
    """
    return para_text(text).replace("\r\n", "<br/>").replace("\n", "<br/>")


def _resolve_pickup_body(pickup_location: Any) -> str:
    """Bepaal de (geescapete) afhaalpunt-tekst uit een object/dict/string.

    Los getrokken uit `build_address_block` zodat de object/dict/string-
    branching niet meetelt in de complexiteit van de aanroeper (radon-gate).
    """
    if hasattr(pickup_location, "name"):
        location_name = pickup_location.name
        location_address = getattr(pickup_location, "address", None)
    elif isinstance(pickup_location, dict):
        location_name = pickup_location.get("name", "")
        location_address = pickup_location.get("address")
    else:
        location_name = str(pickup_location)
        location_address = None

    if not location_name:
        return ""
    if location_address:
        return f"{para_text(location_name)}<br/>{_newlines_to_br(location_address)}"
    return para_text(location_name)


def _build_labeled_panel(
    label_text: str,
    body_html: str,
    *,
    inner_w: float,
    band_w: float,
    c: PDFColors,
    label_style: ParagraphStyle,
    body_style: ParagraphStyle,
) -> Table:
    """Bouw één panel met een mini-uppercase label boven de body.

    Gebruikt voor het Afhaalpunt-blok, met dezelfde visuele structuur als het
    hoofd-adresblok (label-rij + content-rij).
    """
    inner = Table(
        [
            [Paragraph(label_text, label_style)],
            [Paragraph(body_html, body_style)],
        ],
        colWidths=[inner_w - 24],  # 12 LEFTPADDING + 12 RIGHTPADDING van build_panel
    )
    inner.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (0, 0), 3),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 0),
            ]
        )
    )
    return build_panel(
        [["", inner]],
        [band_w, inner_w],
        c,
        band_w=band_w,
    )


def _build_notes_panel(
    body_html: str,
    *,
    width: float,
    c: PDFColors,
    border_w: float = 2,
) -> Table:
    """Opvallend opmerking-blok: gouden kopbalk + witte body + accent-rand.

    Anders dan de andere panels (mini-label boven beige body met goudband links)
    krijgt het opmerking-blok een volle kopbalk in de accentkleur met witte
    "OPMERKINGEN"-tekst, een witte body met de opmerking in bold en een volledige
    accent-rand (volgt de ROUNDEDCORNERS). Zo valt een leveringsinstructie op de
    pakbon meteen op. Zelfde plek in de stapel als voorheen.
    """
    header_style = ParagraphStyle(
        "notes_header",
        fontName=FONT_SEMIBOLD,
        fontSize=7,
        textColor=white,
        leading=10,
    )
    body_style = ParagraphStyle(
        "notes_body",
        fontName=FONT_BOLD,
        fontSize=9,
        textColor=c.text,
        leading=13,
    )
    t = Table(
        [
            [Paragraph(para_text(gettext("Opmerkingen").upper()), header_style)],
            [Paragraph(body_html, body_style)],
        ],
        colWidths=[width],
    )
    t.setStyle(
        TableStyle(
            [
                ("ROUNDEDCORNERS", (6, 6, 6, 6)),
                # Gouden kopbalk (rij 0) + witte body (rij 1).
                ("BACKGROUND", (0, 0), (-1, 0), c.accent),
                ("BACKGROUND", (0, 1), (-1, 1), white),
                # Volle accent-rand rondom (volgt de afronding).
                ("BOX", (0, 0), (-1, -1), border_w, c.accent),
                # Kopbalk-padding (compacte balk).
                ("LEFTPADDING", (0, 0), (-1, 0), 12),
                ("RIGHTPADDING", (0, 0), (-1, 0), 12),
                ("TOPPADDING", (0, 0), (-1, 0), 5),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 5),
                # Body-padding.
                ("LEFTPADDING", (0, 1), (-1, 1), 12),
                ("RIGHTPADDING", (0, 1), (-1, 1), 12),
                ("TOPPADDING", (0, 1), (-1, 1), 10),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 10),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    return t


def build_address_block(
    context: dict[str, Any],
    width: float,
    c: PDFColors,
    address_label: str | None = None,
    contact_label: str | None = None,
    empty_address_text: str | None = None,
    show_pickup: bool = True,
    show_notes: bool = True,
    hide_address_when_empty: bool = False,
) -> Table:
    """Build address block as separate rounded 'panels' with a left gold band.

    `hide_address_when_empty=True` verbergt het adres-label en de
    "Niet van toepassing"-tekst volledig wanneer er geen afleveradres is
    (bv. pickup-only pakbon). Contact-kolom schaalt dan naar volle breedte.
    Factuur-pad gebruikt default (False) zodat een ontbrekend factuuradres
    zichtbaar blijft als data-signaal.
    """
    # Standaardlabels (pakbon) in de actieve taal; de factuur geeft eigen labels mee (65T007).
    address_label = address_label or gettext("Afleveradres")
    contact_label = contact_label or gettext("Contact")
    empty_address_text = empty_address_text or gettext("Niet van toepassing")
    recipient_company = context.get("recipient_company", "")
    recipient_person = context.get("recipient_person", "")
    recipient_phone = context.get("recipient_phone", "")
    recipient_address_lines = context.get("recipient_address_lines", [])
    pickup_location = context.get("pickup_location")
    notes = context.get("notes", "")

    # Fallback: some contexts don't provide recipient_company.
    # Prefer billing_company (B2B) then shipping_company from the Order object/dict.
    if not recipient_company:
        order = context.get("order")
        if isinstance(order, dict):
            recipient_company = order.get("billing_company") or order.get("shipping_company") or ""
        elif order is not None:
            billing_company = getattr(order, "billing_company", "") or ""
            shipping_company = getattr(order, "shipping_company", "") or ""
            recipient_company = billing_company or shipping_company

    style = ParagraphStyle(
        "address",
        fontName=FONT,
        fontSize=9,
        textColor=c.text,
        leading=13,
    )
    label_style = ParagraphStyle(
        "address_label",
        fontName=FONT_SEMIBOLD,
        fontSize=7,
        textColor=c.text_accent,
        leading=10,
        spaceAfter=3,
    )

    band_w = 1 * mm
    inner_w = max(1, width - band_w)

    # Panel 1: main address — 2-koloms als afleveradres gevuld is,
    # 1-koloms als afleveradres ontbreekt en caller dit wil verbergen.
    contact_kop = Paragraph(para_text(contact_label.upper()), label_style)
    left_lines: list[str] = [
        recipient_person or " ",
        recipient_phone or " ",
        recipient_company or " ",
    ]
    left_text = para_lines(left_lines)
    left_content = Paragraph(left_text, style) if left_text else ""

    hide_right = hide_address_when_empty and not recipient_address_lines
    if hide_right:
        addr_inner = Table(
            [
                [contact_kop],
                [left_content],
            ],
            colWidths=[inner_w - 24],
        )
        addr_inner.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (0, 0), 3),
                    ("BOTTOMPADDING", (0, 1), (-1, 1), 0),
                ]
            )
        )
    else:
        _address_label = context.get("recipient_address_label", address_label) or address_label
        address_section_label = Paragraph(para_text(_address_label.upper()), label_style)
        right_lines: list[str] = list(recipient_address_lines) or [empty_address_text]
        right_text = para_lines(right_lines)
        right_content = Paragraph(right_text, style)

        left_w = inner_w * 0.50
        right_w = inner_w * 0.50
        addr_inner = Table(
            [
                [contact_kop, address_section_label],
                [left_content, right_content],
            ],
            colWidths=[left_w - 12, right_w - 12],
        )
        addr_inner.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    # Gutter tussen contact- en adres-kolom (anders bumpen lange namen aan adres)
                    ("RIGHTPADDING", (0, 0), (0, -1), 6 * mm),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, 0), 3),
                    ("BOTTOMPADDING", (0, 1), (-1, 1), 0),
                ]
            )
        )

    panels: list[Table] = [
        build_panel(
            [["", addr_inner]],
            [band_w, inner_w],
            c,
            band_w=band_w,
        )
    ]

    # Panel 2: pickup (optional)
    if show_pickup and pickup_location:
        pickup_body = _resolve_pickup_body(pickup_location)
        panels.append(
            _build_labeled_panel(
                pgettext("locatietype", "Afhaalpunt").upper(),
                pickup_body,
                inner_w=inner_w,
                band_w=band_w,
                c=c,
                label_style=label_style,
                body_style=style,
            )
        )

    # Panel 3: notes (optional) — opvallend: gouden kopbalk + witte body + accent-rand
    if show_notes and notes:
        panels.append(
            _build_notes_panel(
                _newlines_to_br(str(notes)),
                width=inner_w,
                c=c,
            )
        )

    # Stack panels vertically without a shared background
    outer_data = [[p] for p in panels]
    outer = Table(outer_data, colWidths=[width])

    outer_style: list[tuple[Any, ...]] = [
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]
    if len(outer_data) > 1:
        # uniform separation between stacked panels (zelfde gap tussen elk blok)
        outer_style.append(("BOTTOMPADDING", (0, 0), (0, -2), 4))

    outer.setStyle(TableStyle(outer_style))
    return outer
