"""
ReportLab PDF generator for invoices.

Generates A4 invoice PDFs from InvoiceContext dicts, reusing shared PDF building
blocks from orders.pdf.shared.
"""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from typing import Any

from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from orders.pdf._escape import para_text
from orders.pdf.address_panels import build_address_block
from orders.pdf.fonts import FONT, FONT_BOLD, FONT_MEDIUM, FONT_SEMIBOLD
from orders.pdf.shared import (
    A4_HEIGHT,
    A4_WIDTH,
    MARGIN_BOTTOM,
    MARGIN_LEFT,
    MARGIN_RIGHT,
    MARGIN_TOP,
    PDFColors,
    build_header_table,
    build_panel,
    load_colors,
)
from orders.pdf.taal import pdf_bedrag, pdf_datum, pdf_iso_datum, spatieer


def _fmt_eur(amount_str: str) -> str:
    """Bedrag in de documenttaal: NL '21.00' -> '\u20ac 21,00' (65T001, `orders.pdf.taal`)."""
    return pdf_bedrag(amount_str)


def promo_note_text(item: dict[str, Any]) -> str:
    """Kortingsdeel van een factuurregel ("Actiekorting CODE: - € 0,93 incl. btw"); leeg zonder.

    Het regeltotaal is al gekort (docs/features/actiecodes.md, Korting); de notitie legt
    alleen uit waarom het lager is dan prijs x aantal. Geen eigen regel: die zou lijken op
    een tweede aftrek.
    """
    amount = item.get("promo_discount")
    if not amount or not item.get("promo_code"):
        return ""
    # De kolommen kunnen excl. btw zijn; het kortingsdeel is altijd incl. btw, dus zeggen we dat.
    return _("Actiekorting %(code)s: - %(bedrag)s incl. btw") % {
        "code": item["promo_code"],
        "bedrag": _fmt_eur(amount),
    }


def _promo_note_html(item: dict[str, Any], font_size: float) -> str:
    note = promo_note_text(item)
    if not note:
        return ""
    return f'<br/><font size="{max(6, font_size - 2)}"><i>{para_text(note)}</i></font>'


def promo_product_cell(item: dict[str, Any], font_size: float, c: PDFColors) -> Any:
    """Productcel van een verzamelfactuur: de naam, met de kortingsnotitie als die er is.

    Zonder korting blijft het de kale naam (ongewijzigde opmaak); met korting dezelfde
    notitie als in de gewone factuurtabel (koude blik 17 nov, 2e ronde).
    """
    note = _promo_note_html(item, font_size)
    if not note:
        return item["product_name"]
    style = ParagraphStyle(
        "pn_promo", fontName=FONT, fontSize=font_size, textColor=c.text, leading=font_size * 1.3
    )
    return Paragraph(para_text(item["product_name"]) + note, style)


def _find_invoice_font_size(n_items: int) -> int:
    """A4 font ladder voor factuur producttabel."""
    if n_items <= 8:
        return 10
    if n_items <= 12:
        return 9
    if n_items <= 20:
        return 8
    return 8  # paginering neemt over


def generate_invoice_pdf_classic(context: dict[str, Any]) -> bytes:
    """Generate invoice PDF from InvoiceContext dict. Returns PDF bytes."""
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
        bottomMargin=MARGIN_BOTTOM + 12 * mm,  # ruimte voor wettelijke footer
    )

    story: list[Any] = []

    # Blok 1: Header
    story.append(_build_invoice_header(context, available_width, c))
    story.append(Spacer(1, 2 * mm))

    # Blok 2: Adresblok
    story.append(_build_invoice_address(context, available_width, c))
    story.append(Spacer(1, 3 * mm))

    # Blok 3: Producttabel
    story.append(_build_invoice_product_table(context, available_width, c))
    story.append(Spacer(1, 3 * mm))

    # Blok 4: Prijsopbouw
    story.append(_build_price_breakdown(context, available_width, c))
    story.append(Spacer(1, 3 * mm))

    # Blok 5: Betaalblok (conditioneel)
    payment_block = _build_payment_block(context, available_width, c)
    if payment_block:
        story.append(payment_block)
        story.append(Spacer(1, 3 * mm))

    # Blok 5b: Betaalinstructie (alleen als niet betaald)
    payment_instruction = _build_payment_instruction(context, available_width, c)
    if payment_instruction:
        # Kop "Betalen" en de kaarten blijven bij elkaar, ook als de prijsopbouw langer is.
        story.append(KeepTogether([payment_instruction]))

    # Blok 6: Wettelijke footer (via canvas callback)
    def _draw_footer(canvas_obj: Any, doc_obj: Any) -> None:
        _build_legal_footer(canvas_obj, doc_obj, context, available_width, c)

    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes


generate_invoice_pdf = generate_invoice_pdf_classic


def _build_invoice_header(context: dict[str, Any], width: float, c: PDFColors) -> Table:
    """Factuur header: bedrijfsblok | logo | factuur meta."""
    invoice_date = context["invoice_date"]
    due_date = context["due_date"]
    is_credit = context.get("is_credit_note", False)

    if is_credit:
        doc_title = _("Creditfactuur")
        meta_lines = [
            _meta(_("Creditfactuur nr:"), para_text(context["invoice_number"])),
            _meta(_("Datum:"), pdf_datum(invoice_date)),
        ]
        credit_for_number = context.get("credit_for_number", "")
        credit_for_date = context.get("credit_for_date")
        if credit_for_number:
            waarde = para_text(credit_for_number)
            if credit_for_date:
                waarde = para_text(
                    _("%(nummer)s d.d. %(datum)s")
                    % {"nummer": credit_for_number, "datum": pdf_datum(credit_for_date)}
                )
            meta_lines.append(_meta(_("Correctie op:"), waarde))
        correction_reason = context.get("correction_reason", "")
        if correction_reason:
            meta_lines.append(_meta(_("Reden:"), para_text(correction_reason)))
    else:
        doc_title = _("Factuur")
        order_numbers = context.get("order_numbers", [])
        order_display = ", ".join(f"#{nr}" for nr in order_numbers)
        meta_lines = [
            _meta(_("Factuur nr:"), para_text(context["invoice_number"])),
            _meta(_("Factuurdatum:"), pdf_datum(invoice_date)),
            _meta(_("Vervaldatum:"), pdf_datum(due_date)),
            _meta(_("Order:"), para_text(order_display)),
        ]
        aanvulling_op = context.get("aanvulling_op_number", "")
        if aanvulling_op:
            meta_lines.append(_meta(_("Aanvulling op:"), para_text(aanvulling_op)))

    # Bridge tenant_* keys to the packbon_company_block format that
    # build_header_table expects for the left company info block. De
    # regels blijven hier ruwe (niet-geescapete) tekst; build_header_table
    # escaped en bold't de eerste regel (bedrijfsnaam) zelf (R4).
    header_ctx = dict(context)
    if not header_ctx.get("packbon_company_block"):
        lines: list[str] = []
        tenant_name = context.get("tenant_name", "")
        if tenant_name:
            lines.append(tenant_name)
        tenant_address = context.get("tenant_address", "")
        if tenant_address:
            lines.append(tenant_address)
        city_line = f"{context.get('tenant_postcode', '')} {context.get('tenant_city', '')}".strip()
        if city_line:
            lines.append(city_line)
        tenant_phone = context.get("tenant_phone", "")
        if tenant_phone:
            lines.append(_("Tel: %(nummer)s") % {"nummer": tenant_phone})
        tenant_email = context.get("tenant_email", "")
        if tenant_email:
            lines.append(_("Email: %(adres)s") % {"adres": tenant_email})
        if lines:
            header_ctx["packbon_company_block"] = "\n".join(lines)

    return build_header_table(
        header_ctx,
        width,
        c,
        doc_title=doc_title,
        meta_lines=meta_lines,
    )


def _meta(label: str, waarde: str) -> str:
    """Metaregel in de kop: vertaald label vet, waarde al ge-escaped."""
    return f"<b>{para_text(label)}</b> {waarde}"


def _build_invoice_address(context: dict[str, Any], width: float, c: PDFColors) -> Table:
    """Factuuradres. Geen pickup, geen opmerkingen."""
    return build_address_block(
        context,
        width,
        c,
        address_label=_("Factuuradres"),
        contact_label=_("Contact"),
        empty_address_text=_("Niet van toepassing"),
        show_pickup=False,
        show_notes=False,
    )


def _build_invoice_product_table(context: dict[str, Any], width: float, c: PDFColors) -> Table:
    """Producttabel met BTW-kolom. Ondersteunt order-groepering voor verzamelfacturen."""
    is_multi = context.get("is_multi_order", False)
    is_compact = context.get("is_compact_mode", False)
    order_groups = context.get("order_groups", [])

    if is_multi and is_compact and order_groups:
        return _build_compact_product_table(order_groups, width, c)
    if is_multi and order_groups:
        return _build_grouped_product_table(order_groups, width, c)
    return _build_flat_product_table(context, width, c)


def _build_flat_product_table(context: dict[str, Any], width: float, c: PDFColors) -> Table:
    """Producttabel voor 1-order facturen. Los blok zonder goud-band."""
    invoice_lines = context.get("invoice_lines", [])

    # Auto-scaling font
    font_size = _find_invoice_font_size(len(invoice_lines))

    ratios = [0.43, 0.10, 0.15, 0.12, 0.20]
    col_widths = [width * r for r in ratios]

    # Spaced headers
    hdr_style = ParagraphStyle(
        "th", fontName=FONT_SEMIBOLD, fontSize=7, textColor=c.text_light, leading=10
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

    pn_style = ParagraphStyle(
        "pn", fontName=FONT_MEDIUM, fontSize=font_size, textColor=c.text, leading=font_size * 1.3
    )

    for item in invoice_lines:
        if item.get("is_shipping") or item.get("type") == "order_header":
            continue
        rate_pct = f"{Decimal(item['tax_rate']) * 100:.0f}%"
        table_data.append(
            [
                Paragraph(
                    para_text(item["product_name"]) + _promo_note_html(item, font_size), pn_style
                ),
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


def _build_grouped_product_table(
    order_groups: list[dict[str, Any]], width: float, c: PDFColors
) -> Table:
    """Producttabel met order-groepering voor verzamelfacturen.

    Gouden band en beige paneel-achtergrond zitten als kol 0 in dezelfde
    Table; geen build_panel-wrapper. Een 1-row outer Table is niet
    splitsbaar over pagina's en crasht ReportLab bij >40 regels (zie
    test_grouped_pdf_overflows_to_second_page).
    """
    total_lines = sum(g["item_count"] for g in order_groups)
    font_size = _find_invoice_font_size(total_lines + len(order_groups) * 2)
    header_font_size = font_size + 1

    band_w = 1 * mm
    panel_pad_h = 12  # zelfde L/R padding als build_panel
    inner_w = width - band_w - 2 * panel_pad_h

    ratios = [0.43, 0.10, 0.15, 0.12, 0.20]
    data_widths = [inner_w * r for r in ratios]
    col_widths = [band_w, *data_widths]

    # Tabel header: lege cel voor band + 5 data-kolommen
    table_data: list[list[Any]] = [
        ["", _("Product"), _("Aantal"), _("Prijs"), _("BTW"), _("Totaal")]
    ]
    style_cmds: list[tuple[Any, ...]] = [
        # Goud band (kol 0): geen padding, accent over alle rijen
        ("BACKGROUND", (0, 0), (0, -1), c.accent),
        ("LEFTPADDING", (0, 0), (0, -1), 0),
        ("RIGHTPADDING", (0, 0), (0, -1), 0),
        ("TOPPADDING", (0, 0), (0, -1), 0),
        ("BOTTOMPADDING", (0, 0), (0, -1), 0),
        # Beige paneel-achtergrond als default op alle data-cellen
        ("BACKGROUND", (1, 0), (-1, -1), c.background_dark),
        # Inter-cell padding op data-kolommen
        ("LEFTPADDING", (1, 0), (-1, -1), 4),
        ("RIGHTPADDING", (1, 0), (-1, -1), 4),
        # Panel L/R padding op rand-kolommen
        ("LEFTPADDING", (1, 0), (1, -1), panel_pad_h),
        ("RIGHTPADDING", (-1, 0), (-1, -1), panel_pad_h),
        # Tabel-header rij (kol 1..-1)
        ("TEXTCOLOR", (1, 0), (-1, 0), c.text),
        ("FONTNAME", (1, 0), (-1, 0), FONT_BOLD),
        ("FONTSIZE", (1, 0), (-1, 0), font_size),
        ("TOPPADDING", (1, 0), (-1, 0), 14),  # 4 row-pad + 10 panel-top
        ("BOTTOMPADDING", (1, 0), (-1, 0), 4),
        # Alignment per data-kolom (verschoven met +1 vs origineel)
        ("ALIGN", (2, 0), (2, -1), "CENTER"),
        ("ALIGN", (3, 0), (3, -1), "RIGHT"),
        ("ALIGN", (4, 0), (4, -1), "CENTER"),
        ("ALIGN", (5, 0), (5, -1), "RIGHT"),
    ]

    for group in order_groups:
        # Order header strip
        row_idx = len(table_data)
        order_label = (
            _("Bestelling #%(nummer)s") % {"nummer": group["order_number"]}
            + f" \u2014 {_fmt_date(group['order_date'])}"
        )
        table_data.append(["", order_label, "", "", "", _fmt_eur(group["order_total"])])
        style_cmds.extend(
            [
                ("BACKGROUND", (1, row_idx), (-1, row_idx), c.background_light),
                ("FONTNAME", (1, row_idx), (-1, row_idx), FONT_BOLD),
                ("FONTSIZE", (1, row_idx), (-1, row_idx), header_font_size),
                ("TEXTCOLOR", (1, row_idx), (-1, row_idx), c.text),
                ("TOPPADDING", (1, row_idx), (-1, row_idx), 6),
                ("BOTTOMPADDING", (1, row_idx), (-1, row_idx), 4),
                ("SPAN", (1, row_idx), (4, row_idx)),
            ]
        )

        # Product regels
        for item in group["items"]:
            if item.get("is_shipping"):
                continue
            row_idx = len(table_data)
            rate_pct = f"{Decimal(item['tax_rate']) * 100:.0f}%"
            table_data.append(
                [
                    "",
                    promo_product_cell(item, font_size, c),
                    str(item["quantity"]),
                    _fmt_eur(item["unit_price"]),
                    rate_pct,
                    _fmt_eur(item["line_total"]),
                ]
            )
            style_cmds.extend(
                [
                    ("FONTNAME", (1, row_idx), (-1, row_idx), FONT),
                    ("FONTSIZE", (1, row_idx), (-1, row_idx), font_size),
                    ("TEXTCOLOR", (1, row_idx), (-1, row_idx), c.text),
                    ("BOTTOMPADDING", (1, row_idx), (-1, row_idx), 5),
                    ("TOPPADDING", (1, row_idx), (-1, row_idx), 5),
                ]
            )

        # Subtotaal per order
        row_idx = len(table_data)
        table_data.append(["", "", "", "", _("Subtotaal"), _fmt_eur(group["order_total"])])
        style_cmds.extend(
            [
                ("FONTNAME", (1, row_idx), (-1, row_idx), FONT_BOLD),
                ("FONTSIZE", (1, row_idx), (-1, row_idx), font_size),
                ("TEXTCOLOR", (1, row_idx), (-1, row_idx), c.text_light),
                ("LINEABOVE", (4, row_idx), (5, row_idx), 0.5, c.border_light),
                ("TOPPADDING", (1, row_idx), (-1, row_idx), 4),
                ("BOTTOMPADDING", (1, row_idx), (-1, row_idx), 4),
            ]
        )

    # Extra panel-bottom padding op de allerlaatste data-rij (4 + 10)
    style_cmds.append(("BOTTOMPADDING", (1, -1), (-1, -1), 14))

    table = Table(table_data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle(style_cmds))
    return table


def _build_compact_product_table(
    order_groups: list[dict[str, Any]], width: float, c: PDFColors
) -> Table:
    """Compacte producttabel: 1 regel per order (voor 10+ orders).

    Zelfde flat-Table structuur als _build_grouped_product_table om
    splitsen over pagina's mogelijk te maken.
    """
    font_size = _find_invoice_font_size(len(order_groups))

    band_w = 1 * mm
    panel_pad_h = 12
    inner_w = width - band_w - 2 * panel_pad_h

    # 4 data-kolommen: Bestelling, Datum, Producten, Totaal
    ratios = [0.30, 0.20, 0.25, 0.25]
    data_widths = [inner_w * r for r in ratios]
    col_widths = [band_w, *data_widths]

    table_data: list[list[Any]] = [["", _("Bestelling"), _("Datum"), _("Producten"), _("Totaal")]]

    for group in order_groups:
        item_count = group["item_count"]
        product_label = ngettext("%(aantal)s product", "%(aantal)s producten", item_count) % {
            "aantal": item_count
        }
        table_data.append(
            [
                "",
                f"#{group['order_number']}",
                _fmt_date(group["order_date"]),
                product_label,
                _fmt_eur(group["order_total"]),
            ]
        )

    style_cmds: list[tuple[Any, ...]] = [
        # Goud band (kol 0)
        ("BACKGROUND", (0, 0), (0, -1), c.accent),
        ("LEFTPADDING", (0, 0), (0, -1), 0),
        ("RIGHTPADDING", (0, 0), (0, -1), 0),
        ("TOPPADDING", (0, 0), (0, -1), 0),
        ("BOTTOMPADDING", (0, 0), (0, -1), 0),
        # Beige paneel-achtergrond
        ("BACKGROUND", (1, 0), (-1, -1), c.background_dark),
        # Inter-cell padding
        ("LEFTPADDING", (1, 0), (-1, -1), 4),
        ("RIGHTPADDING", (1, 0), (-1, -1), 4),
        # Panel L/R padding
        ("LEFTPADDING", (1, 0), (1, -1), panel_pad_h),
        ("RIGHTPADDING", (-1, 0), (-1, -1), panel_pad_h),
        # Header
        ("TEXTCOLOR", (1, 0), (-1, 0), c.text),
        ("FONTNAME", (1, 0), (-1, 0), FONT_BOLD),
        ("FONTSIZE", (1, 0), (-1, 0), font_size),
        ("TOPPADDING", (1, 0), (-1, 0), 14),
        ("BOTTOMPADDING", (1, 0), (-1, 0), 4),
        # Data rijen
        ("FONTNAME", (1, 1), (-1, -1), FONT),
        ("FONTSIZE", (1, 1), (-1, -1), font_size),
        ("TEXTCOLOR", (1, 1), (-1, -1), c.text),
        ("TOPPADDING", (1, 1), (-1, -1), 3),
        ("BOTTOMPADDING", (1, 1), (-1, -1), 3),
        # Alignment (verschoven met +1: kol 4 = Totaal-rechts)
        ("ALIGN", (4, 0), (4, -1), "RIGHT"),
    ]

    # Extra panel-bottom padding op de allerlaatste data-rij
    style_cmds.append(("BOTTOMPADDING", (1, -1), (-1, -1), 13))

    table = Table(table_data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle(style_cmds))
    return table


def _fmt_date(date_str: str) -> str:
    """ISO-datum in de documenttaal: NL '2026-03-15' -> '15/03/2026' (65T001)."""
    return pdf_iso_datum(date_str)


def _build_price_breakdown(context: dict[str, Any], width: float, c: PDFColors) -> Table:
    """Prijsopbouw als apart beige blok met PRIJSOPBOUW label."""
    label_style = ParagraphStyle(
        "totals_label",
        fontName=FONT_SEMIBOLD,
        fontSize=7,
        textColor=c.text_accent,
        leading=10,
    )
    k_style = ParagraphStyle(
        "totals_k", fontName=FONT, fontSize=9, textColor=c.text_light, leading=12
    )
    v_style = ParagraphStyle(
        "totals_v",
        fontName=FONT_SEMIBOLD,
        fontSize=9,
        textColor=c.text,
        leading=12,
        alignment=TA_RIGHT,
    )
    total_k = ParagraphStyle(
        "total_k", fontName=FONT_BOLD, fontSize=11, textColor=c.text, leading=14
    )
    total_v = ParagraphStyle(
        "total_v",
        fontName=FONT_BOLD,
        fontSize=11,
        textColor=c.text_accent,
        leading=14,
        alignment=TA_RIGHT,
    )

    rows: list[list[Any]] = [
        [
            Paragraph(spatieer(_("Prijsopbouw")), label_style),
            "",
        ],
        [
            Paragraph(_("Subtotaal excl. BTW"), k_style),
            Paragraph(_fmt_eur(context["subtotal_excl_vat"]), v_style),
        ],
    ]

    for vat_line in context.get("vat_lines", []):
        rows.append(
            [
                Paragraph(_("BTW %(tarief)s") % {"tarief": vat_line["rate_display"]}, k_style),
                Paragraph(_fmt_eur(vat_line["amount"]), v_style),
            ]
        )

    shipping = context.get("shipping_amount", "0.00")
    if Decimal(shipping) != 0:
        rows.append(
            [Paragraph(_("Verzendkosten"), k_style), Paragraph(_fmt_eur(shipping), v_style)]
        )

    total_row_idx = len(rows)
    rows.append(
        [
            Paragraph(_("Totaal incl. BTW"), total_k),
            Paragraph(_fmt_eur(context["total_incl_vat"]), total_v),
        ]
    )
    if context.get("te_betalen"):
        # Deels betaald aan de kassa: het betaalde deel eraf, de rest staat open.
        rows.append(
            [
                Paragraph(_("Al betaald"), k_style),
                Paragraph("-" + _fmt_eur(context["al_betaald"]), v_style),
            ]
        )
        rows.append(
            [
                Paragraph(_("Nog te betalen"), total_k),
                Paragraph(_fmt_eur(context["te_betalen"]), total_v),
            ]
        )

    table = Table(rows, colWidths=[width * 0.6, width * 0.4])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), c.background),
                ("ROUNDEDCORNERS", (8, 8, 8, 8)),
                ("LEFTPADDING", (0, 0), (-1, -1), 12),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ("TOPPADDING", (0, 0), (-1, 0), 10),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 2),
                ("TOPPADDING", (0, 1), (-1, -2), 3),
                ("BOTTOMPADDING", (0, 1), (-1, -2), 3),
                ("LINEABOVE", (0, total_row_idx), (-1, total_row_idx), 1.5, c.accent),
                ("TOPPADDING", (0, total_row_idx), (-1, total_row_idx), 8),
                ("BOTTOMPADDING", (0, total_row_idx), (-1, total_row_idx), 10),
                ("SPAN", (0, 0), (1, 0)),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    return table


def _build_payment_instruction(context: dict[str, Any], width: float, c: PDFColors) -> Table | None:
    """Betaalsectie: alleen tonen als niet betaald.

    Een open factuur krijgt de sectie "Betalen" met een kaart per route
    (overmaken, iDEAL | Wero, Bitcoin); zie ``orders/pdf/pay_section.py``. Geen
    enkele route = geen sectie. Een creditfactuur krijgt in plaats daarvan de
    slotregel dat het bedrag wordt teruggestort.
    """
    if context.get("payment_is_paid") is True:
        return None

    if context.get("is_credit_note"):
        # Een creditfactuur is geld terug naar de klant: geen betaalinstructie.
        # Zie docs/features/creditfactuur-terugstorten.md. Groen paneel: groene
        # band links + lichte achtergrond.
        band_w = 3
        style = ParagraphStyle(
            "payment_instruction",
            fontName=FONT,
            fontSize=9,
            textColor=c.text,
            leading=9 * 1.5,
        )
        return _green_panel([[Paragraph(_credit_refund_text(), style)]], band_w, width - band_w)

    from orders.pdf.pay_section import build_pay_section

    return build_pay_section(context, width, c)


def _credit_refund_text() -> str:
    """Paneel bij een creditfactuur: kop en zin in de documenttaal, ge-escaped."""
    kop = para_text(_("Terugbetaling").upper())
    zin = para_text(_("Dit bedrag storten wij terug op je rekening."))
    return f"<font color='#6b8e5a'><b>{kop}</b></font><br/><br/>{zin}"


def _green_panel(rows: list[list[Any]], band_w: float, inner_w: float) -> Table:
    """Groen omkaderd paneel (betaalinstructie of terugbetaling)."""
    content = Table(rows, colWidths=[inner_w - 24])
    content.setStyle(
        TableStyle(
            [
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    panel = Table([["", content]], colWidths=[band_w, inner_w])
    panel.setStyle(
        TableStyle(
            [
                ("ROUNDEDCORNERS", (8, 8, 8, 8)),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#6b8e5a")),
                ("BACKGROUND", (1, 0), (-1, -1), colors.HexColor("#f0f5ed")),
                ("LEFTPADDING", (0, 0), (0, -1), 0),
                ("RIGHTPADDING", (0, 0), (0, -1), 0),
                ("TOPPADDING", (0, 0), (0, -1), 0),
                ("BOTTOMPADDING", (0, 0), (0, -1), 0),
                ("LEFTPADDING", (1, 0), (-1, -1), 12),
                ("RIGHTPADDING", (1, 0), (-1, -1), 12),
                ("TOPPADDING", (1, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (1, 0), (-1, -1), 10),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    return panel


def betaalblok_cellen(context: dict[str, Any]) -> list[list[str]]:
    """Cellen van het betaalblok in de documenttaal; label en waarde ge-escaped (65T004)."""

    def cel(label: str, waarde: object) -> str:
        return f"<b>{para_text(label)}</b> {para_text(waarde or '-')}"

    rijen = [
        [
            cel(_("Betaalwijze:"), context.get("payment_method_display")),
            cel(_("Status:"), context.get("payment_status_display")),
        ]
    ]
    mollie_id = context.get("mollie_payment_id")
    paid_at = context.get("paid_at")
    if mollie_id or paid_at:
        betaald_op = pdf_datum(paid_at) if paid_at else None
        rijen.append([cel(_("Referentie:"), mollie_id), cel(_("Betaald op:"), betaald_op)])
    return rijen


def _build_payment_block(context: dict[str, Any], width: float, c: PDFColors) -> Table | None:
    """Betaalblok. Retourneert None als geen betaaldata."""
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
    content_w = width - band_w
    inner = Table(grid, colWidths=[content_w * 0.5, content_w * 0.5])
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

    return build_panel([["", inner]], [band_w, content_w], c)


def _build_legal_footer(
    canvas_obj: Any,
    doc_obj: Any,
    context: dict[str, Any],
    width: float,
    c: PDFColors,
) -> None:
    """Wettelijke footer vast op 6mm van onderkant."""
    parts: list[str] = []
    kvk = context.get("legal_kvk", "")
    btw = context.get("legal_btw", "")
    iban = context.get("legal_iban", "")
    if kvk:
        parts.append(_("KvK: %(nummer)s") % {"nummer": kvk})
    if btw:
        parts.append(_("BTW: %(nummer)s") % {"nummer": btw})
    if iban:
        parts.append(f"IBAN: {iban}")

    if not parts:
        return

    text = "  |  ".join(parts)

    canvas_obj.saveState()
    canvas_obj.setFont(FONT, 7)
    canvas_obj.setFillColor(c.text_light)
    text_width = canvas_obj.stringWidth(text, FONT, 7)
    x = doc_obj.leftMargin + (width - text_width) / 2
    y = 6 * mm
    canvas_obj.drawString(x, y, text)
    canvas_obj.restoreState()
