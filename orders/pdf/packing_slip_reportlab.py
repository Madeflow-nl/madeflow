"""
ReportLab PDF generator for packing slips.

Provides absolute control over layout with fixed blocks and auto-scaling product table.
"""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.utils import translation
from django.utils.translation import gettext, pgettext

from core.logging import get_logger
from orders.packing_slip_context import shipping_label
from orders.utils import keuze_tekst

if TYPE_CHECKING:
    from orders.models import OrderLine

logger = get_logger(__name__)

try:
    from reportlab.graphics.shapes import Drawing, Rect
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    from orders.pdf.address_panels import build_address_block
    from orders.pdf.fonts import FONT, FONT_BOLD, FONT_MEDIUM, FONT_SEMIBOLD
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

    REPORTLAB_AVAILABLE = True
except ImportError as e:
    REPORTLAB_AVAILABLE = False
    logger.warning(f"ReportLab not available: {e}. Install with: pip install reportlab")


def shipping_rows(context: dict[str, Any], show_prices: bool, style: Any) -> list[list[Any]]:
    """Verzendkosten als tabelrijen onderaan, zonder aantal en vinkvak.

    De inpakker telt ze niet; alleen met prijzen op de pakbon heeft de regel betekenis.
    Gedeeld door de classic- en de flow-renderer.
    """
    from xml.sax.saxutils import escape

    from reportlab.platypus import Paragraph

    if not show_prices:
        return []
    return [
        [
            Paragraph(escape(shipping_label(line)), style),
            "",
            "",
            "",
            f"€ {line.display_total_incl_vat:.2f}",
        ]
        for line in context.get("shipping_lines", [])
    ]


# Fixed block heights (approximate, will be measured)
LOGO_HEIGHT = 15 * mm
HEADER_HEIGHT = 20 * mm
ADDRESS_HEIGHT = 40 * mm  # Will vary, but reserve space
FOOTER_HEIGHT = 25 * mm


def _calculate_text_height(
    text: str, width: float, font_size: int, line_height: float = 1.2
) -> float:
    """Calculate height needed for wrapped text."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    words = text.split()
    lines = []
    current_line = []
    current_width = 0

    for word in words:
        word_width = stringWidth(word, FONT, font_size)
        if current_width + word_width + stringWidth(" ", FONT, font_size) <= width:
            current_line.append(word)
            current_width += word_width + stringWidth(" ", FONT, font_size)
        else:
            if current_line:
                lines.append(" ".join(current_line))
            current_line = [word]
            current_width = word_width

    if current_line:
        lines.append(" ".join(current_line))

    return len(lines) * font_size * line_height


def _calculate_table_height(
    order_lines: list[OrderLine],
    font_size: int,
    available_width: float,
    show_prices: bool,
    paper_size: str,
) -> float:
    """Calculate total height needed for product table."""
    # Column widths
    if paper_size == "A5":
        col_product = available_width * 0.45
    else:  # A4
        col_product = available_width * 0.50
    # Header row height
    header_height = font_size * 1.5

    # Calculate row heights
    total_height = header_height
    min_row_height = font_size * 1.2

    for line in order_lines:
        product_name = line_display_name(line)

        # Calculate wrapped height for product name
        row_height = _calculate_text_height(product_name, col_product, font_size)
        row_height = max(row_height, min_row_height)
        total_height += row_height

    # Totals row
    total_height += font_size * 1.5

    # Payment row if prices shown
    if show_prices:
        total_height += font_size * 1.2

    return total_height


def _find_optimal_font_size(
    order_lines: list[OrderLine],
    available_height: float,
    available_width: float,
    show_prices: bool,
    paper_size: str,
    max_items: int = 20,
) -> tuple[int, bool]:
    """
    Find optimal font size for product table.

    Returns:
        (font_size, needs_pagination)
    """
    # Font size ladder: try progressively smaller sizes
    if paper_size == "A5":
        font_sizes = [12, 10, 9, 8, 7]
    else:  # A4
        font_sizes = [12, 11, 10, 9, 8]

    n_items = len(order_lines)

    for font_size in font_sizes:
        table_height = _calculate_table_height(
            order_lines, font_size, available_width, show_prices, paper_size
        )

        if table_height <= available_height:
            logger.info(
                f"PACKBON_REPORTLAB: Found font_size={font_size} for {n_items} items, height={table_height:.1f}mm <= {available_height:.1f}mm"
            )
            return font_size, False

    # None fit - check if we should paginate
    if n_items <= max_items:
        # Force minimum font size and reduce spacing
        min_font = min(font_sizes)
        logger.warning(
            f"PACKBON_REPORTLAB: {n_items} items don't fit even at {min_font}pt, forcing minimum"
        )
        return min_font, False
    else:
        # Allow pagination
        logger.info(
            f"PACKBON_REPORTLAB: {n_items} items > {max_items}, allowing pagination with font_size={font_sizes[0]}"
        )
        return font_sizes[0], True


def _build_product_table(
    order_lines: list[OrderLine],
    context: dict[str, Any],
    font_size: int,
    width: float,
    paper_size: str,
    c: PDFColors,
) -> list[Any]:
    """Build product table with auto-scaling.

    Returnt een vlakke lijst Flowables ([table, Spacer, totals_table, ...]) zodat
    ReportLab de producttabel natuurlijk over pagina's kan splitsen via
    `repeatRows=1`. Een wrapper-Table zou dat splitsen blokkeren omdat een
    Table-rij niet over pagina's mag breken.
    """
    show_prices = context.get("packbon_show_prices", False)

    from xml.sax.saxutils import escape as _xml_escape

    from reportlab.lib.styles import ParagraphStyle as _ParagraphStyle
    from reportlab.platypus import KeepInFrame as _KeepInFrame
    from reportlab.platypus import Paragraph as _Paragraph

    _product_font = max(8, font_size - (1 if paper_size == "A5" else 0))
    _product_style = _ParagraphStyle(
        name="packbon_product",
        fontName=FONT_MEDIUM,
        fontSize=_product_font,
        leading=_product_font
        + 2,  # iets meer regelafstand zodat descenders (p/g/y/j) niet worden geraakt
        textColor=c.text,
        wordWrap="CJK",  # betere woord-breking bij lange tokens
        splitLongWords=1,  # breek ook lange woorden zonder spaties
    )
    _product_max_height = (
        _product_style.leading * 2
    ) + 2  # max 2 regels (+2pt slack tegen clipping)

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

    # Column widths
    if paper_size == "A5":
        col_product = width * 0.45
        col_qty = 14 * mm
        col_check = 18 * mm
        col_price = 18 * mm if show_prices else 0
        col_total = 20 * mm if show_prices else 0
    else:  # A4
        col_product = width * 0.50
        col_qty = 16 * mm
        col_check = 20 * mm
        col_price = 20 * mm if show_prices else 0
        col_total = 22 * mm if show_prices else 0

    # Header with styled Paragraphs
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT

    _hdr_style = _ParagraphStyle(
        "ph", fontName=FONT_SEMIBOLD, fontSize=7, textColor=c.text_light, leading=10
    )
    header_row: list[Any] = [
        _Paragraph(
            "&nbsp;".join(_xml_escape(teken) for teken in gettext("Product").upper()), _hdr_style
        ),
        _Paragraph(
            _xml_escape(gettext("Aantal")),
            _ParagraphStyle("phc", parent=_hdr_style, alignment=TA_CENTER),
        ),
        _Paragraph(
            _xml_escape(pgettext("pakbon", "Check")),
            _ParagraphStyle("phc2", parent=_hdr_style, alignment=TA_CENTER),
        ),
    ]
    col_widths = [col_product, col_qty, col_check]
    if show_prices:
        header_row.extend(
            [
                _Paragraph(
                    _xml_escape(gettext("Prijs")),
                    _ParagraphStyle("phr", parent=_hdr_style, alignment=TA_RIGHT),
                ),
                _Paragraph(
                    _xml_escape(gettext("Totaal")),
                    _ParagraphStyle("phr2", parent=_hdr_style, alignment=TA_RIGHT),
                ),
            ]
        )
        col_widths.extend([col_price, col_total])

    # Rows
    table_data = [header_row]

    # Use totals from context if available, otherwise calculate
    total_quantity = context.get("total_quantity", 0)
    total_amount = context.get("total_amount", Decimal("0.00"))

    # Calculate totals if not in context or zero
    if total_quantity == 0:
        total_quantity = sum(line.quantity for line in order_lines)

    if total_amount == 0 or total_amount == Decimal("0.00"):
        if show_prices:
            total_amount = sum(line.display_total_incl_vat for line in order_lines)

    for line in order_lines:
        options_text = ""
        product_name = line_display_name(line)
        if line.product and getattr(line.product, "variant_name", None):
            product_name += f" – {line.product.variant_name}"
        if hasattr(line, "selected_options") and line.selected_options:
            options_text = ", ".join(keuze_tekst(opt) for opt in line.selected_options)
        quantity = line.quantity
        if show_prices:
            unit_price = line.unit_price_incl_vat
            line_total = line.display_total_incl_vat

        # Build paragraph content with optional options + custom-text subtext
        para_content = _xml_escape(product_name or "")
        if options_text:
            para_content += (
                f'<br/><font size="{max(6, _product_font - 2)}">{_xml_escape(options_text)}</font>'
            )
        custom_text = getattr(line, "custom_text", None)
        if custom_text:
            para_content += (
                f'<br/><font size="{max(6, _product_font - 2)}"><i>{_xml_escape(gettext("Tekst:"))} '
                f"{_xml_escape(custom_text)}</i></font>"
            )
        product_p = _Paragraph(para_content, _product_style)

        # A5 hard-freeze: clamp altijd naar max 2 regels zodat row-height voorspelbaar blijft
        # en totals niet richting page-break worden geduwd.
        if paper_size == "A5":
            product_cell = _KeepInFrame(
                col_product,
                _product_max_height,
                [_Paragraph(para_content, _product_style)],
                mode="truncate",
                hAlign="LEFT",
                vAlign="TOP",
            )
        else:
            product_cell = product_p

        row = [product_cell, str(quantity), checkbox_cell]

        if show_prices:
            row.extend([f"€ {unit_price:.2f}", f"€ {line_total:.2f}"])

        table_data.append(row)

    table_data.extend(shipping_rows(context, show_prices, _product_style))

    # Typography: slightly lighter on A5 without changing layout logic
    table_font_size = max(8, font_size - (1 if paper_size == "A5" else 0))

    # Totals row with BTW inline next to "Totaal" text
    if show_prices:
        btw_amount = sum(
            (line.total_tax or Decimal("0.00"))
            for line in order_lines + context.get("shipping_lines", [])
        )

        # Create Paragraph with Totaal + BTW (smaller font, baseline aligned)
        totaal = _xml_escape(gettext("Totaal"))
        incl_btw = _xml_escape(gettext("incl. BTW")).replace(" ", "&nbsp;")
        totaal_with_btw = _Paragraph(
            f"""<b>{totaal}</b> <font name="{FONT}" size="{table_font_size - 2}">{incl_btw}&nbsp;€&nbsp;{btw_amount:.2f}</font>""",
            _ParagraphStyle(
                "totaal_btw",
                fontName=FONT_BOLD,
                fontSize=table_font_size,
                textColor=c.text_accent,
                leading=table_font_size * 1.2,
            ),
        )
        totals_row = [
            totaal_with_btw,
            str(total_quantity),
            checkbox_cell,
            "",
            f"€ {total_amount:.2f}",
        ]
    else:
        totals_row = [gettext("Totaal"), str(total_quantity), checkbox_cell]

    # Payment line (rendered OUTSIDE the rounded panel so the gold band stops at totals)
    payment_text: str | None = None
    if show_prices:
        order = context.get("order")
        if order:
            payment_text = getattr(order, "packing_slip_payment_text", "") or ""
            payment_text = (payment_text.strip() if payment_text else "") or None

    # Product table as standalone block (no gold band panel)

    # Styles (headers styled via Paragraph, not TableStyle font commands)
    style_commands = [
        # Header
        ("BACKGROUND", (0, 0), (-1, 0), c.background_dark),
        ("LINEBELOW", (0, 0), (-1, 0), 1.5, c.border_light),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
        ("TOPPADDING", (0, 0), (-1, 0), 6),
        # Data rows
        ("FONTNAME", (0, 1), (-1, -1), FONT),
        ("FONTSIZE", (0, 1), (-1, -1), table_font_size),
        ("TEXTCOLOR", (0, 1), (-1, -1), c.text),
        ("ALIGN", (1, 1), (1, -1), "CENTER"),  # Quantity (centered)
        ("ALIGN", (2, 1), (2, -1), "CENTER"),  # Check
        (
            "VALIGN",
            (1, 1),
            (-1, -1),
            "TOP",
        ),  # bij 2-regelige productnaam: cijfers/checkbox boven houden
        ("BOTTOMPADDING", (0, 1), (-1, -1), 4),
        ("TOPPADDING", (0, 1), (-1, -1), 4),
        ("TOPPADDING", (2, 1), (2, 1), 4),  # 1e data-rij: checkbox extra lucht
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]

    if show_prices:
        style_commands.extend(
            [
                ("ALIGN", (3, 1), (3, -1), "RIGHT"),  # Price
                ("ALIGN", (4, 1), (4, -1), "RIGHT"),  # Total
                ("ALIGN", (3, 0), (3, 0), "RIGHT"),  # Prijs header aligns with numbers
                ("ALIGN", (4, 0), (4, 0), "RIGHT"),  # Totaal header aligns with numbers
            ]
        )

    # Zebra-tint op data-rijen
    zebra_bg = colors.HexColor("#fdfcfa")
    for i in range(1, len(table_data)):
        if i % 2 == 0:
            style_commands.append(("BACKGROUND", (0, i), (-1, i), zebra_bg))
        else:
            style_commands.append(("BACKGROUND", (0, i), (-1, i), colors.white))

    if col_widths:
        current_w = sum(col_widths)
        if current_w > 0 and abs(current_w - width) > 0.1:
            scale = width / current_w
            col_widths = [w * scale for w in col_widths]

    style_commands.append(("ROUNDEDCORNERS", (8, 8, 8, 8)))
    table = Table(table_data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle(style_commands))

    # Separate totals block (beige rounded card)
    totals_table = Table([totals_row], colWidths=col_widths)
    totals_style: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), c.background),
        ("ROUNDEDCORNERS", (8, 8, 8, 8)),
        ("LINEABOVE", (0, 0), (-1, 0), 1, c.accent),
        ("TEXTCOLOR", (0, 0), (-1, 0), c.text_accent),
        ("FONTNAME", (0, 0), (-1, 0), FONT_BOLD),
        ("FONTSIZE", (0, 0), (-1, 0), table_font_size),
        ("TOPPADDING", (0, 0), (-1, 0), 8),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("ALIGN", (1, 0), (1, 0), "CENTER"),
        ("ALIGN", (2, 0), (2, 0), "CENTER"),
        ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
    ]
    if show_prices:
        totals_style.append(("ALIGN", (4, 0), (4, 0), "RIGHT"))
    totals_table.setStyle(TableStyle(totals_style))

    flowables: list[Any] = [table, Spacer(1, 3 * mm), totals_table]

    if payment_text:
        payment_line = Table([[f"{gettext('Betaalwijze:')} {payment_text}"]], colWidths=[width])
        payment_line.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, -1), FONT_BOLD),
                    ("FONTSIZE", (0, 0), (-1, -1), table_font_size),
                    ("TEXTCOLOR", (0, 0), (-1, -1), c.text),
                    ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]
            )
        )
        flowables.append(payment_line)

    return flowables


def _build_footer(context: dict[str, Any], width: float, c: PDFColors) -> Table:
    """Build minimal footer: bottom-left order company (bold, only if present)."""
    # --- Order company name (bold, only if present)
    order_company = (
        context.get("recipient_company")
        or context.get("order_company_name")
        or context.get("order_company")
        or ""
    ).strip()

    order = context.get("order")
    if not order_company and order:
        billing_company = getattr(order, "billing_company", "") or ""
        shipping_company = getattr(order, "shipping_company", "") or ""
        order_company = str(
            billing_company or shipping_company or getattr(order, "company", "") or ""
        ).strip()

    # Keep footer height stable: truncate extreme company names
    if order_company and len(order_company) > 90:
        order_company = order_company[:87].rstrip() + "…"

    # Minimal HTML escaping for Paragraph markup safety
    if order_company:
        order_company = (
            order_company.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        )

    footer_font_size = 11
    style = ParagraphStyle(
        "footer_company",
        fontName=FONT_SEMIBOLD,
        fontSize=footer_font_size,
        textColor=c.text_accent,
        leading=footer_font_size * 1.3,
    )

    cell = Paragraph(f"<b>{order_company}</b>", style) if order_company else ""
    table = Table([[cell]], colWidths=[width])
    table.setStyle(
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
    return table


# ---------------------------------------------------------------------------
# A4 vs A5 "profile knobs" (ReportLab pakbon) — bewust in code, niet in settings
#
# Doel:
# - Deterministische output: dezelfde input ⇒ dezelfde PDF (handig voor tests + evidence screenshots).
# - Anti-configurator: we houden het bij 2 vaste profielen (A4/A5) om combinatorische layout-chaos te voorkomen.
#
# Defaults (huidige waarheid):
# - Default paper_size is "A5" (zie generate_packing_slip_pdf_reportlab(..., paper_size="A5")).
# - Page sizes: A4_WIDTH/A4_HEIGHT en A5_WIDTH/A5_HEIGHT; get_page_size() default naar A5.
# - "Reserved space" (margins/blocks): header_space=30mm, address_space=50mm, footer_space=30mm.
# - Font-size auto-fit (per paper):
#   - A5: [12, 10, 9, 8, 7]
#   - A4: [12, 11, 10, 9, 8]
#   (zie _find_optimal_font_size(...))
# - Tabel-typografie nuance: table_font_size = max(8, font_size - 1) op A5 (zie _build_product_table()).
# - Product table layout knoppen zitten in _build_product_table(): colWidths + A4/A5-branches (houd ze dáár).
#
# Waar je dit veilig aanpast:
# - Behandel deze functies als de "profile boundary":
#   1) get_page_size()                   (papierformaat)
#   2) _find_optimal_font_size()         (font-size ladder + pagination policy)
#   3) generate_packing_slip_pdf_reportlab() (reserved spaces / available_height)
#   4) _build_product_table()            (colWidths + A4/A5-specifieke tabelknoppen)
# - Voeg geen nieuwe paper_size-ifs toe op andere plekken: dan versplintert het profiel en wordt testen lastig.
# ---------------------------------------------------------------------------


def generate_packing_slip_pdf_classic(context: dict[str, Any], paper_size: str = "A5") -> bytes:
    """Pakbon-PDF in de taal van de bestelling (`document_language`, 65T007)."""
    with translation.override(context.get("document_language") or "nl"):
        return _generate_classic(context, paper_size)


def _generate_classic(context: dict[str, Any], paper_size: str = "A5") -> bytes:
    """
    Generate packing slip PDF using ReportLab with absolute layout control.

    Args:
        context: Template context from build_packing_slip_context
        paper_size: "A5" or "A4"

    Returns:
        PDF bytes
    """
    # Load colors from BrandKit
    order = context.get("order")
    tenant = order.tenant if order else None
    c = load_colors(tenant=tenant)

    # Get page dimensions
    page_width, page_height = get_page_size(paper_size)
    available_width = page_width - MARGIN_LEFT - MARGIN_RIGHT

    # Calculate available height for content
    # Reserve space for: header, address, footer, margins
    header_space = 30 * mm
    address_space = 50 * mm  # Will vary, but reserve
    footer_space = 0 * mm
    available_height = (
        page_height - MARGIN_TOP - MARGIN_BOTTOM - header_space - address_space - footer_space
    )

    # Get order lines
    order_lines = context.get("order_lines", [])
    n_items = len(order_lines)
    show_prices = context.get("packbon_show_prices", False)

    # Find optimal font size
    font_size, needs_pagination = _find_optimal_font_size(
        order_lines, available_height, available_width, show_prices, paper_size, max_items=20
    )

    if settings.DEBUG:
        logger.info(
            f"PACKBON_REPORTLAB: paper={paper_size}, items={n_items}, font_size={font_size}, pagination={needs_pagination}"
        )

    # Create PDF
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=(page_width, page_height),
        leftMargin=MARGIN_LEFT,
        rightMargin=MARGIN_RIGHT,
        topMargin=MARGIN_TOP * 0.8,  # header ~20% closer to top edge
        bottomMargin=MARGIN_BOTTOM,
    )

    # Build story
    story = []

    # Header
    header_table = build_header_table(
        context, available_width, c, doc_title=context.get("document_title")
    )
    story.append(header_table)
    story.append(Spacer(1, 1.4 * mm))

    # Address block — verberg afleveradres-kop bij pickup-only orders
    # Laadlijst (interne bestelling): het punt staat al onder de titel, geen adresblok.
    if context.get("toon_adresblok", True):
        address_table = build_address_block(
            context, available_width, c, hide_address_when_empty=True
        )
        story.append(address_table)
        story.append(Spacer(1, 1.4 * mm))

    # Product table: ReportLab splitst zelf op rij-niveau via `repeatRows=1`.
    # Geen handmatige chunk-pre-paginering meer: die produceerde een totals-rij
    # per chunk met per-chunk BTW (regressie pakbon-2026-0007).
    product_flowables = _build_product_table(
        order_lines, context, font_size, available_width, paper_size, c
    )
    story.extend(product_flowables)

    # Footer: draw fixed at bottom-left of the page (so it never "floats" under the product table)
    sort_label = context.get("sort_label", "")

    def _draw_footer(canvas_obj: Any, doc_obj: Any) -> None:
        footer_table = _build_footer(context, available_width, c)
        footer_table.wrap(available_width, 0)
        footer_table.drawOn(canvas_obj, doc_obj.leftMargin, 6 * mm)
        render_sort_footer(
            canvas_obj, sort_label, x=doc_obj.leftMargin, y=2 * mm, fill_color=c.text_light
        )

    # Build PDF
    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes


generate_packing_slip_pdf_reportlab = generate_packing_slip_pdf_classic
