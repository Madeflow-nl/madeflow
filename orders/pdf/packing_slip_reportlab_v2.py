"""Flow-variant van de pakbon-PDF-renderer.

Wrapt adres/pickup/notes-panels in `SplittableBandedPanel` zodat ze over
pagina-einden mogen splitsen. De producttabel blijft een plain Table met
`repeatRows=1` zonder panel-decoratie (zoals classic); ReportLab regelt
paginering automatisch. Handmatige PageBreak-logica uit classic (regels
620-631) is hier niet nodig.

Hergebruikt classic-helpers voor producttabel, footer, font-sizing en
address-contract (contact/adres-lijnen uit context).

Introduction in COMMIT_3. In COMMIT_5 vervangt deze file `packing_slip_reportlab.py`
onder de oorspronkelijke naam.
"""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from reportlab.graphics.shapes import Drawing, Rect
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    Flowable,
    KeepInFrame,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from orders.pdf._escape import para_text
from orders.pdf.flowables import SplittableBandedPanel
from orders.pdf.fonts import FONT, FONT_BOLD
from orders.pdf.packing_slip_reportlab import (
    _build_footer,
    _find_optimal_font_size,
    shipping_rows,
)
from orders.pdf.packing_slip_sections import render_sort_footer
from orders.pdf.shared import (
    MARGIN_BOTTOM,
    MARGIN_LEFT,
    MARGIN_RIGHT,
    MARGIN_TOP,
    PDFColors,
    build_header_table,
    get_page_size,
    line_display_name,
    load_colors,
)


def generate_packing_slip_pdf_flow(context: dict[str, Any], paper_size: str = "A5") -> bytes:
    """Generate packing slip PDF with splittable panels. Returns PDF bytes."""
    order = context.get("order")
    tenant = order.tenant if order else None
    c = load_colors(tenant=tenant)

    page_width, page_height = get_page_size(paper_size)
    available_width = page_width - MARGIN_LEFT - MARGIN_RIGHT

    header_space = 30 * mm
    address_space = 50 * mm
    available_height = page_height - MARGIN_TOP - MARGIN_BOTTOM - header_space - address_space

    order_lines = context.get("order_lines", [])
    show_prices = context.get("packbon_show_prices", False)
    font_size, _ = _find_optimal_font_size(
        order_lines, available_height, available_width, show_prices, paper_size, max_items=20
    )

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=(page_width, page_height),
        leftMargin=MARGIN_LEFT,
        rightMargin=MARGIN_RIGHT,
        topMargin=MARGIN_TOP * 0.8,
        bottomMargin=MARGIN_BOTTOM,
    )

    story: list[Any] = []
    story.append(
        build_header_table(context, available_width, c, doc_title=context.get("document_title"))
    )
    story.append(Spacer(1, 1.4 * mm))

    panels = (
        _build_address_panels_flow(context, available_width, c)
        if context.get("toon_adresblok", True)
        else []
    )
    for panel in panels:
        story.append(panel)
        story.append(Spacer(1, 1.4 * mm))

    story.append(
        _build_product_table_flow(order_lines, context, font_size, available_width, paper_size, c)
    )

    sort_label = context.get("sort_label", "")

    def _draw_footer(canvas_obj: Any, doc_obj: Any) -> None:
        footer_table = _build_footer(context, available_width, c)
        footer_table.wrap(available_width, 0)
        footer_table.drawOn(canvas_obj, doc_obj.leftMargin, 6 * mm)
        render_sort_footer(
            canvas_obj,
            sort_label,
            x=doc_obj.leftMargin,
            y=2 * mm,
            fill_color=c.text_light,
        )

    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes


def _build_address_panels_flow(
    context: dict[str, Any], width: float, c: PDFColors
) -> list[Flowable]:
    """Bouw de adres-sub-panels als `SplittableBandedPanel`-flowables.

    Spiegelt `orders.pdf.shared.build_address_block`: hoofd-panel (contact +
    adres), optioneel pickup-panel, optioneel notes-panel. Styling (kleuren,
    padding, band-breedte) is gelijk aan classic.
    """
    recipient_company = context.get("recipient_company", "")
    recipient_person = context.get("recipient_person", "")
    recipient_phone = context.get("recipient_phone", "")
    recipient_address_lines = context.get("recipient_address_lines", [])
    pickup_location = context.get("pickup_location")
    notes = context.get("notes", "")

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
        leading=12,
    )

    band_w = 1 * mm
    inner_w = max(1.0, width - band_w - 16)

    left_lines = [
        "<b>T.a.v.</b>",
        para_text(recipient_person) or " ",
        para_text(recipient_phone) or " ",
        para_text(recipient_company) or " ",
    ]
    left_text = "<br/>".join(left_lines)

    address_label = context.get("recipient_address_label", "Afleveradres") or "Afleveradres"
    right_lines = [f"<b>{para_text(address_label)}:</b>"]
    if recipient_address_lines:
        right_lines.extend(para_text(line) for line in recipient_address_lines)
    else:
        right_lines.append("Niet van toepassing")
    right_text = "<br/>".join(right_lines)

    left_w = inner_w * 0.45
    right_w = inner_w * 0.55
    address_inner = Table(
        [[Paragraph(left_text, style), Paragraph(right_text, style)]],
        colWidths=[left_w, right_w],
    )
    address_inner.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )

    panels: list[Flowable] = [_wrap_panel(address_inner, c)]

    if pickup_location:
        if hasattr(pickup_location, "name"):
            location_name = pickup_location.name
            location_address = getattr(pickup_location, "address", None)
        elif isinstance(pickup_location, dict):
            location_name = pickup_location.get("name", "")
            location_address = pickup_location.get("address")
        else:
            location_name = str(pickup_location)
            location_address = None

        pickup_text = f"<b>Afhaalpunt:</b> {para_text(location_name)}"
        if location_address:
            pickup_text += f"<br/>{para_text(location_address)}"

        pickup_inner = Table([[Paragraph(pickup_text, style)]], colWidths=[inner_w])
        pickup_inner.setStyle(_no_pad_style())
        panels.append(_wrap_panel(pickup_inner, c))

    if notes:
        notes_html = para_text(str(notes)).replace("\r\n", "<br/>").replace("\n", "<br/>")
        notes_text = f"<b>Opmerkingen:</b><br/>{notes_html}"
        notes_inner = Table([[Paragraph(notes_text, style)]], colWidths=[inner_w])
        notes_inner.setStyle(_no_pad_style())
        panels.append(_wrap_panel(notes_inner, c))

    return panels


def _wrap_panel(inner: Flowable, c: PDFColors) -> SplittableBandedPanel:
    return SplittableBandedPanel(inner, bg_color=c.background_dark, band_color=c.accent)


def _build_product_table_flow(
    order_lines: list[Any],
    context: dict[str, Any],
    font_size: int,
    width: float,
    paper_size: str,
    c: PDFColors,
) -> Flowable:
    """Producttabel voor flow-mode. Inner Table met `repeatRows=1`, gewikkeld
    in `SplittableBandedPanel` (witte achtergrond + gouden band links) zodat
    het blok visueel aansluit bij classic en toch over pagina-einden mag
    splitsen. Vervangt de atomic `ROUNDEDCORNERS`-wrap uit classic.
    """
    show_prices = context.get("packbon_show_prices", False)
    table_font_size = max(8, font_size - (1 if paper_size == "A5" else 0))
    product_style = ParagraphStyle(
        name="packbon_product_flow",
        fontName=FONT,
        fontSize=table_font_size,
        leading=table_font_size + 2,
        textColor=c.text,
        wordWrap="CJK",
        splitLongWords=1,
    )
    product_max_height = product_style.leading * 2 + 2

    def _checkboxes(box: float, gap: float) -> Drawing:
        r = 3
        d = Drawing((box * 2) + gap, box)
        d.add(Rect(0, 0, box, box, rx=r, ry=r, strokeWidth=1, fillColor=None, strokeColor=c.text))
        d.add(
            Rect(
                box + gap,
                0,
                box,
                box,
                rx=r,
                ry=r,
                strokeWidth=1,
                fillColor=None,
                strokeColor=c.text,
            )
        )
        return d

    checkbox_cell = _checkboxes(box=font_size, gap=5)

    if paper_size == "A5":
        col_product = width * 0.45
        col_qty = 14 * mm
        col_check = 18 * mm
        col_price = 18 * mm if show_prices else 0
        col_total = 20 * mm if show_prices else 0
    else:
        col_product = width * 0.50
        col_qty = 16 * mm
        col_check = 20 * mm
        col_price = 20 * mm if show_prices else 0
        col_total = 22 * mm if show_prices else 0

    header_row = ["Product", "Aantal", "Check"]
    col_widths = [col_product, col_qty, col_check]
    if show_prices:
        header_row.extend(["Prijs", "Totaal"])
        col_widths.extend([col_price, col_total])

    data: list[list[Any]] = [header_row]

    total_quantity = context.get("total_quantity", 0) or sum(
        (line.quantity or 0) for line in order_lines
    )
    total_amount: Decimal = context.get("total_amount", Decimal("0.00")) or Decimal("0.00")

    for line in order_lines:
        product_name = line_display_name(line)
        if line.product and getattr(line.product, "variant_name", None):
            product_name += f" – {line.product.variant_name}"
        para_content = xml_escape(product_name or "")
        product_p = Paragraph(para_content, product_style)
        if paper_size == "A5":
            product_cell = KeepInFrame(
                col_product,
                product_max_height,
                [Paragraph(para_content, product_style)],
                mode="truncate",
                hAlign="LEFT",
                vAlign="TOP",
            )
        else:
            product_cell = product_p

        row: list[Any] = [product_cell, str(line.quantity or 0), checkbox_cell]
        if show_prices:
            row.extend(
                [
                    f"€ {line.unit_price_incl_vat:.2f}",
                    f"€ {line.display_total_incl_vat:.2f}",
                ]
            )
        data.append(row)

    data.extend(shipping_rows(context, show_prices, product_style))

    totals_row: list[Any] = ["Totaal", str(total_quantity), checkbox_cell]
    if show_prices:
        totals_row.extend(["", f"€ {total_amount:.2f}"])
    data.append(totals_row)
    totals_idx = len(data) - 1

    style_cmds: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), c.background_dark),
        ("TEXTCOLOR", (0, 0), (-1, 0), c.text),
        ("FONTNAME", (0, 0), (-1, 0), FONT_BOLD),
        ("FONTSIZE", (0, 0), (-1, 0), table_font_size),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
        ("TOPPADDING", (0, 0), (-1, 0), 4),
        ("ALIGN", (1, 0), (1, 0), "CENTER"),
        ("ALIGN", (2, 0), (2, 0), "CENTER"),
        ("FONTNAME", (0, 1), (-1, -1), FONT),
        ("FONTSIZE", (0, 1), (-1, -1), table_font_size),
        ("TEXTCOLOR", (0, 1), (-1, -1), c.text),
        ("ALIGN", (1, 1), (1, -1), "CENTER"),
        ("ALIGN", (2, 1), (2, -1), "CENTER"),
        ("VALIGN", (1, 1), (-1, -1), "TOP"),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 4),
        ("TOPPADDING", (0, 1), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("BACKGROUND", (0, totals_idx), (-1, totals_idx), c.background_dark),
        ("TEXTCOLOR", (0, totals_idx), (-1, totals_idx), c.text_accent),
        ("FONTNAME", (0, totals_idx), (-1, totals_idx), FONT_BOLD),
        ("LINEABOVE", (0, totals_idx), (-1, totals_idx), 1, c.accent),
        ("TOPPADDING", (0, totals_idx), (-1, totals_idx), 4),
        ("BOTTOMPADDING", (0, totals_idx), (-1, totals_idx), 4),
    ]
    if show_prices:
        style_cmds.extend(
            [
                ("ALIGN", (3, 1), (3, -1), "RIGHT"),
                ("ALIGN", (4, 1), (4, -1), "RIGHT"),
                ("ALIGN", (3, 0), (3, 0), "RIGHT"),
                ("ALIGN", (4, 0), (4, 0), "RIGHT"),
            ]
        )

    # Zebra-tint op data-rijen (niet op header en totals)
    zebra_bg = colors.HexColor("#fdfcfa")
    for i in range(1, totals_idx):
        if i % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, i), (-1, i), zebra_bg))

    # Schaal kolombreedtes zodat de tabel exact binnen de breedte past.
    current_w = sum(col_widths)
    if current_w > 0 and abs(current_w - width) > 0.1:
        scale = width / current_w
        col_widths = [w * scale for w in col_widths]

    style_cmds.append(("ROUNDEDCORNERS", (8, 8, 8, 8)))

    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle(style_cmds))
    return table


def _no_pad_style() -> TableStyle:
    return TableStyle(
        [
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ]
    )
