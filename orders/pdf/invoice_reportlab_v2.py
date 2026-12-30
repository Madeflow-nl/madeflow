"""Flow-variant van de factuur-PDF-renderer.

Gebruikt `SplittableBandedPanel` zodat producttabel en betaalblok mogen
doorlopen over pagina-einden. Styling (kleuren, padding, corner-radius, font)
blijft 1-op-1 identiek aan classic; alleen de split-capability is anders.

Header, adres, prijsopbouw, betaalinstructie en legal-footer hergebruiken de
classic-helpers (die staan op het splits-pad niet in de weg; adresblok blijft
bewust atomic via `build_panel`).

Introduction in COMMIT_2. In COMMIT_5 vervangt dit bestand `invoice_reportlab.py`
onder de oorspronkelijke naam; classic-code en de dispatcher verdwijnen dan.
"""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape as _xml_escape

from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    Flowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from orders.pdf.flowables import SplittableBandedPanel
from orders.pdf.fonts import FONT, FONT_BOLD, FONT_MEDIUM, FONT_SEMIBOLD
from orders.pdf.invoice_reportlab import (
    _build_invoice_address,
    _build_invoice_header,
    _build_legal_footer,
    _build_payment_instruction,
    _build_price_breakdown,
    _find_invoice_font_size,
    _fmt_date,
    _fmt_eur,
    _promo_note_html,
    betaalblok_cellen,
    promo_product_cell,
)
from orders.pdf.shared import (
    A4_HEIGHT,
    A4_WIDTH,
    MARGIN_BOTTOM,
    MARGIN_LEFT,
    MARGIN_RIGHT,
    MARGIN_TOP,
    PDFColors,
    load_colors,
)
from orders.pdf.taal import spatieer


def generate_invoice_pdf_flow(context: dict[str, Any]) -> bytes:
    """Generate invoice PDF with splittable panels. Returns PDF bytes."""
    c = load_colors(tenant=context.get("tenant"))

    page_width, page_height = A4_WIDTH, A4_HEIGHT
    available_width = page_width - MARGIN_LEFT - MARGIN_RIGHT

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=(page_width, page_height),
        leftMargin=MARGIN_LEFT,
        rightMargin=MARGIN_RIGHT,
        topMargin=MARGIN_TOP,
        bottomMargin=MARGIN_BOTTOM + 12 * mm,
    )

    story: list[Any] = []

    story.append(_build_invoice_header(context, available_width, c))
    story.append(Spacer(1, 2 * mm))

    story.append(_build_invoice_address(context, available_width, c))
    story.append(Spacer(1, 3 * mm))

    story.append(_build_invoice_product_table_flow(context, available_width, c))
    story.append(Spacer(1, 3 * mm))

    story.append(_build_price_breakdown(context, available_width, c))
    story.append(Spacer(1, 3 * mm))

    # De balk betaalwijze/status alleen op een betaalde factuur ("Betaald op").
    # Bij een open factuur zegt de sectie "Betalen" hieronder het al, beter.
    betaald = context.get("payment_is_paid") is True
    payment_block = _build_payment_block_flow(context, available_width, c) if betaald else None
    if payment_block:
        story.append(payment_block)
        story.append(Spacer(1, 3 * mm))

    payment_instruction = _build_payment_instruction(context, available_width, c)
    if payment_instruction:
        # Kop "Betalen" en de kaarten blijven bij elkaar, ook als de prijsopbouw langer is.
        story.append(KeepTogether([payment_instruction]))

    def _draw_footer(canvas_obj: Any, doc_obj: Any) -> None:
        _build_legal_footer(canvas_obj, doc_obj, context, available_width, c)

    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes


def _wrap_in_panel(inner: Flowable, c: PDFColors) -> SplittableBandedPanel:
    return SplittableBandedPanel(inner, bg_color=c.background_dark, band_color=c.accent)


def _build_invoice_product_table_flow(
    context: dict[str, Any], width: float, c: PDFColors
) -> Flowable:
    """Producttabel in flow-mode. Dispatcht naar flat/grouped/compact zoals classic."""
    is_multi = context.get("is_multi_order", False)
    is_compact = context.get("is_compact_mode", False)
    order_groups = context.get("order_groups", [])

    if is_multi and is_compact and order_groups:
        return _build_compact_product_table_flow(order_groups, width, c)
    if is_multi and order_groups:
        return _build_grouped_product_table_flow(order_groups, width, c)
    return _build_flat_product_table_flow(context, width, c)


def _build_flat_product_table_flow(context: dict[str, Any], width: float, c: PDFColors) -> Flowable:
    """Flat producttabel, los blok zonder goud-band."""
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT

    invoice_lines = context.get("invoice_lines", [])
    font_size = _find_invoice_font_size(len(invoice_lines))

    ratios = [0.43, 0.10, 0.15, 0.12, 0.20]
    col_widths = [width * r for r in ratios]

    hdr_style = ParagraphStyle(
        "th", fontName=FONT_SEMIBOLD, fontSize=7, textColor=c.text_light, leading=10
    )
    pn_style = ParagraphStyle(
        "pn", fontName=FONT_MEDIUM, fontSize=font_size, textColor=c.text, leading=font_size * 1.3
    )

    table_data: list[list[Any]] = [
        [
            Paragraph(spatieer(_("Product")), hdr_style),
            Paragraph(_("Aantal"), ParagraphStyle("thc", parent=hdr_style, alignment=TA_CENTER)),
            Paragraph(_("Prijs"), ParagraphStyle("thr", parent=hdr_style, alignment=TA_RIGHT)),
            Paragraph(_("BTW"), ParagraphStyle("thc2", parent=hdr_style, alignment=TA_CENTER)),
            Paragraph(_("Totaal"), ParagraphStyle("thr2", parent=hdr_style, alignment=TA_RIGHT)),
        ]
    ]
    for item in invoice_lines:
        if item.get("is_shipping") or item.get("type") == "order_header":
            continue
        rate_pct = f"{Decimal(item['tax_rate']) * 100:.0f}%"
        product_html = _xml_escape(str(item["product_name"]))
        custom_text = item.get("custom_text") or ""
        if custom_text:
            product_html += (
                f'<br/><font size="{max(6, font_size - 2)}"><i>Tekst: '
                f"{_xml_escape(custom_text)}</i></font>"
            )
        product_html += _promo_note_html(item, font_size)
        table_data.append(
            [
                Paragraph(product_html, pn_style),
                str(item["quantity"]),
                _fmt_eur(item["unit_price"]),
                rate_pct,
                _fmt_eur(item["line_total"]),
            ]
        )

    style_cmds: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), c.background_dark),
        ("LINEBELOW", (0, 0), (-1, 0), 1.5, c.border_light),
        ("TOPPADDING", (0, 0), (-1, 0), 6),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
        ("FONTNAME", (0, 1), (-1, -1), FONT),
        ("FONTSIZE", (0, 1), (-1, -1), font_size),
        ("TEXTCOLOR", (0, 1), (-1, -1), c.text),
        ("TOPPADDING", (0, 1), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("ALIGN", (1, 0), (1, -1), "CENTER"),
        ("ALIGN", (2, 0), (2, -1), "RIGHT"),
        ("ALIGN", (3, 0), (3, -1), "CENTER"),
        ("ALIGN", (4, 0), (4, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROUNDEDCORNERS", (8, 8, 8, 8)),
    ]

    zebra_bg = colors.HexColor("#fdfcfa")
    for i in range(1, len(table_data)):
        if i % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, i), (-1, i), zebra_bg))
        else:
            style_cmds.append(("BACKGROUND", (0, i), (-1, i), colors.white))

    table = Table(table_data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle(style_cmds))
    return table


def _build_grouped_product_table_flow(
    order_groups: list[dict[str, Any]], width: float, c: PDFColors
) -> Flowable:
    """Producttabel met order-groepering, flow-variant."""
    total_lines = sum(g["item_count"] for g in order_groups)
    font_size = _find_invoice_font_size(total_lines + len(order_groups) * 2)
    header_font_size = font_size + 1

    band_w = 1 * mm
    panel_pad = 8 + 8
    inner_w = width - band_w - panel_pad
    ratios = [0.43, 0.10, 0.15, 0.12, 0.20]
    col_widths = [inner_w * r for r in ratios]

    table_data: list[list[Any]] = [[_("Product"), _("Aantal"), _("Prijs"), _("BTW"), _("Totaal")]]
    style_cmds: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), c.background_dark),
        ("TEXTCOLOR", (0, 0), (-1, 0), c.text),
        ("FONTNAME", (0, 0), (-1, 0), FONT_BOLD),
        ("FONTSIZE", (0, 0), (-1, 0), font_size),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
        ("TOPPADDING", (0, 0), (-1, 0), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("ALIGN", (1, 0), (1, -1), "CENTER"),
        ("ALIGN", (2, 0), (2, -1), "RIGHT"),
        ("ALIGN", (3, 0), (3, -1), "CENTER"),
        ("ALIGN", (4, 0), (4, -1), "RIGHT"),
    ]

    for group in order_groups:
        row_idx = len(table_data)
        order_label = (
            _("Bestelling #%(nummer)s") % {"nummer": group["order_number"]}
            + f" \u2014 {_fmt_date(group['order_date'])}"
        )
        table_data.append([order_label, "", "", "", _fmt_eur(group["order_total"])])
        style_cmds.extend(
            [
                ("BACKGROUND", (0, row_idx), (-1, row_idx), c.background_light),
                ("FONTNAME", (0, row_idx), (-1, row_idx), FONT_BOLD),
                ("FONTSIZE", (0, row_idx), (-1, row_idx), header_font_size),
                ("TEXTCOLOR", (0, row_idx), (-1, row_idx), c.text),
                ("TOPPADDING", (0, row_idx), (-1, row_idx), 6),
                ("BOTTOMPADDING", (0, row_idx), (-1, row_idx), 4),
                ("SPAN", (0, row_idx), (3, row_idx)),
            ]
        )

        for item in group["items"]:
            if item.get("is_shipping"):
                continue
            row_idx = len(table_data)
            rate_pct = f"{Decimal(item['tax_rate']) * 100:.0f}%"
            table_data.append(
                [
                    promo_product_cell(item, font_size, c),
                    str(item["quantity"]),
                    _fmt_eur(item["unit_price"]),
                    rate_pct,
                    _fmt_eur(item["line_total"]),
                ]
            )
            style_cmds.extend(
                [
                    ("FONTNAME", (0, row_idx), (-1, row_idx), FONT),
                    ("FONTSIZE", (0, row_idx), (-1, row_idx), font_size),
                    ("TEXTCOLOR", (0, row_idx), (-1, row_idx), c.text),
                    ("BOTTOMPADDING", (0, row_idx), (-1, row_idx), 3),
                    ("TOPPADDING", (0, row_idx), (-1, row_idx), 3),
                ]
            )

        row_idx = len(table_data)
        table_data.append(["", "", "", _("Subtotaal"), _fmt_eur(group["order_total"])])
        style_cmds.extend(
            [
                ("FONTNAME", (0, row_idx), (-1, row_idx), FONT_BOLD),
                ("FONTSIZE", (0, row_idx), (-1, row_idx), font_size),
                ("TEXTCOLOR", (0, row_idx), (-1, row_idx), c.text_light),
                ("LINEABOVE", (3, row_idx), (4, row_idx), 0.5, c.border_light),
                ("TOPPADDING", (0, row_idx), (-1, row_idx), 4),
                ("BOTTOMPADDING", (0, row_idx), (-1, row_idx), 4),
            ]
        )

    inner_table = Table(table_data, colWidths=col_widths, repeatRows=1)
    inner_table.setStyle(TableStyle(style_cmds))
    return _wrap_in_panel(inner_table, c)


def _build_compact_product_table_flow(
    order_groups: list[dict[str, Any]], width: float, c: PDFColors
) -> Flowable:
    """Compacte producttabel, flow-variant."""
    font_size = _find_invoice_font_size(len(order_groups))

    band_w = 1 * mm
    panel_pad = 8 + 8
    inner_w = width - band_w - panel_pad
    ratios = [0.30, 0.20, 0.25, 0.25]
    col_widths = [inner_w * r for r in ratios]

    table_data: list[list[Any]] = [[_("Bestelling"), _("Datum"), _("Producten"), _("Totaal")]]
    for group in order_groups:
        item_count = group["item_count"]
        product_label = ngettext("%(aantal)s product", "%(aantal)s producten", item_count) % {
            "aantal": item_count
        }
        table_data.append(
            [
                f"#{group['order_number']}",
                _fmt_date(group["order_date"]),
                product_label,
                _fmt_eur(group["order_total"]),
            ]
        )

    style_cmds: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), c.background_dark),
        ("TEXTCOLOR", (0, 0), (-1, 0), c.text),
        ("FONTNAME", (0, 0), (-1, 0), FONT_BOLD),
        ("FONTSIZE", (0, 0), (-1, 0), font_size),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
        ("TOPPADDING", (0, 0), (-1, 0), 4),
        ("FONTNAME", (0, 1), (-1, -1), FONT),
        ("FONTSIZE", (0, 1), (-1, -1), font_size),
        ("TEXTCOLOR", (0, 1), (-1, -1), c.text),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 3),
        ("TOPPADDING", (0, 1), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("ALIGN", (3, 0), (3, -1), "RIGHT"),
    ]

    inner_table = Table(table_data, colWidths=col_widths, repeatRows=1)
    inner_table.setStyle(TableStyle(style_cmds))
    return _wrap_in_panel(inner_table, c)


def _build_payment_block_flow(
    context: dict[str, Any], width: float, c: PDFColors
) -> Flowable | None:
    """Betaalblok, flow-variant. None als geen betaaldata."""
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph

    method = context.get("payment_method_display")
    status = context.get("payment_status_display")
    if not method and not status:
        return None

    font_size = 9
    style = ParagraphStyle(
        "payment",
        fontName=FONT,
        fontSize=font_size,
        textColor=c.text,
        leading=font_size * 1.3,
    )

    grid = [[Paragraph(cel, style) for cel in rij] for rij in betaalblok_cellen(context)]

    band_w = 1 * mm
    panel_pad = 8 + 8
    inner_w = width - band_w - panel_pad
    inner = Table(grid, colWidths=[inner_w * 0.5, inner_w * 0.5])
    inner.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return _wrap_in_panel(inner, c)
