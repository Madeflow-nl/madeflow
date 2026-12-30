"""
PDF generator for order matrix (orders per customer × product).
"""

from __future__ import annotations

from datetime import date
from io import BytesIO
from typing import TYPE_CHECKING, Any

from orders.pdf._escape import para_text

if TYPE_CHECKING:
    from core.models import Tenant

from django.db.models import QuerySet
from django.http import HttpResponse
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from branding.models import BrandKit
from branding.services_packbon import (
    packbon_color_accent,
    packbon_color_background_dark,
    packbon_color_text,
    packbon_color_text_accent,
)
from orders.models import Order


def build_order_matrix_data(
    orders: QuerySet[Order],
) -> dict[str, Any]:
    """
    Build matrix data for the order matrix PDF.

    Args:
        orders: QuerySet of Order objects with prefetched lines/products

    Returns:
        dict with:
            - products: list of dicts with id, sku, name (sorted by SKU)
            - groups: list of dicts with location_name and rows
            - total_row: dict with quantities
    """
    products_by_id: dict[int, dict[str, Any]] = {}
    groups_by_location: dict[str, list[dict[str, Any]]] = {}

    # Process orders
    for order in orders:
        location_name = order.pickup_location.name if order.pickup_location else "Geen locatie"
        customer_name = order.customer.name if order.customer else "Onbekend"

        # Get quantities per product for this order
        quantities: dict[int, int] = {}
        for line in order.lines.all():
            product = line.product
            if product is None:
                # Vrije regel: geen product om in de productie-matrix als rij te tonen.
                continue
            if product.id not in products_by_id:
                products_by_id[product.id] = {
                    "id": product.id,
                    "sku": product.sku or "",
                    "name": product.name,
                }
            qty = line.quantity or 0
            if qty > 0:
                quantities[product.id] = quantities.get(product.id, 0) + qty

        if quantities:
            if location_name not in groups_by_location:
                groups_by_location[location_name] = []
            groups_by_location[location_name].append(
                {
                    "label": customer_name,
                    "quantities": quantities,
                }
            )

    # Sort products by SKU
    products = sorted(products_by_id.values(), key=lambda p: p["sku"] or "zzz")

    # Build groups list sorted by location name
    groups = []
    for location_name in sorted(groups_by_location.keys()):
        groups.append(
            {
                "location_name": location_name,
                "rows": groups_by_location[location_name],
            }
        )

    # Build total_row (sum of all order rows + extra_row)
    total_quantities: dict[int, int] = {}
    for group in groups:
        for row in group["rows"]:
            for product_id, qty in row["quantities"].items():  # type: ignore[index]
                total_quantities[product_id] = total_quantities.get(product_id, 0) + qty

    return {
        "products": products,
        "groups": groups,
        "total_row": {"quantities": total_quantities},
    }


def build_order_matrix_pdf_response(
    matrix_data: dict[str, Any],
    start_date: date,
    end_date: date,
    location_name: str | None = None,
    tenant: Tenant | None = None,
) -> HttpResponse:
    """
    Build a PDF HttpResponse showing the order matrix.

    Args:
        matrix_data: Data from build_order_matrix_data()
        start_date: Start date of the range
        end_date: End date of the range
        location_name: Location name for subtitle, or None for "Alle locaties"

    Returns:
        HttpResponse with PDF attachment
    """
    # Load BrandKit colors as local variables
    kit = BrandKit.load(tenant=tenant)
    accent = colors.HexColor(packbon_color_accent(kit))
    surface = colors.HexColor(packbon_color_background_dark(kit))
    text_color = colors.HexColor(packbon_color_text(kit))
    text_accent = colors.HexColor(packbon_color_text_accent(kit))

    pdf_buffer = BytesIO()
    doc = SimpleDocTemplate(
        pdf_buffer,
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
    )

    styles = getSampleStyleSheet()
    story = []

    # Title and filename
    if start_date == end_date:
        title_date = start_date.strftime("%d/%m/%Y")
        filename = f"ordermatrix-{start_date.isoformat()}.pdf"
    else:
        title_date = f"{start_date.strftime('%d/%m/%Y')} t/m {end_date.strftime('%d/%m/%Y')}"
        filename = f"ordermatrix-{start_date.isoformat()}-tot-{end_date.isoformat()}.pdf"

    story.append(Paragraph(f"Ordermatrix — {title_date}", styles["Title"]))
    subtitle = location_name or "Alle locaties"
    story.append(Paragraph(para_text(subtitle), styles["Normal"]))
    story.append(Spacer(1, 8))

    products = matrix_data["products"]
    groups = matrix_data["groups"]
    extra_row = matrix_data.get("extra_row")
    total_row = matrix_data["total_row"]

    # Handle empty data
    if not products:
        story.append(Paragraph("Geen productie voor deze periode.", styles["Normal"]))
        doc.build(story)
        pdf_value = pdf_buffer.getvalue()
        pdf_buffer.close()

        response = HttpResponse(pdf_value, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    # Styles for header cells
    header_sku_style = ParagraphStyle(
        "HeaderSKU",
        parent=styles["Normal"],
        fontSize=6,
        fontName="Helvetica-Bold",
        alignment=1,  # CENTER
        leading=7,
    )
    header_name_style = ParagraphStyle(
        "HeaderName",
        parent=styles["Normal"],
        fontSize=6,
        alignment=1,  # CENTER
        leading=7,
    )

    # Build header row with SKU + name per product
    header_row = [""]  # First column for customer name
    for product in products:
        sku_para = Paragraph(para_text(product["sku"]), header_sku_style)
        name_para = Paragraph(para_text(product["name"]), header_name_style)
        # Combine SKU and name in a mini-table for the header cell
        header_row.append(Table([[sku_para], [name_para]], colWidths=[None]))

    table_data = [header_row]
    row_types = ["header"]  # Track row types for styling

    # Add order rows grouped by location
    multiple_locations = len(groups) > 1

    for group in groups:
        # Add location header row if multiple locations
        if multiple_locations:
            location_row = [group["location_name"]] + [""] * len(products)
            table_data.append(location_row)
            row_types.append("location_header")

        # Add customer rows
        for row in group["rows"]:
            data_row = [row["label"]]
            for product in products:
                qty = row["quantities"].get(product["id"], 0)
                data_row.append(str(qty) if qty else "")
            table_data.append(data_row)
            row_types.append("data")

    # Add extra (Winkel) row if present
    if extra_row:
        extra_data_row = [extra_row["label"]]
        for product in products:
            qty = extra_row["quantities"].get(product["id"], 0)
            extra_data_row.append(str(qty) if qty else "")
        table_data.append(extra_data_row)
        row_types.append("extra")

    # Add total row
    total_data_row = ["Totaal"]
    for product in products:
        qty = total_row["quantities"].get(product["id"], 0)
        total_data_row.append(str(qty) if qty else "")
    table_data.append(total_data_row)
    row_types.append("total")

    # Calculate column widths
    # A4 landscape width ~ 297mm, minus margins = ~277mm
    available_width = 277 * mm
    label_col_width = 120
    remaining_width = available_width - label_col_width
    product_col_width = remaining_width / len(products) if products else 50

    col_widths = [label_col_width] + [product_col_width] * len(products)

    table = Table(table_data, colWidths=col_widths, repeatRows=1)

    # Build style commands
    style_commands = [
        # Header row
        ("BACKGROUND", (0, 0), (-1, 0), surface),
        ("LINEBELOW", (0, 0), (-1, 0), 1.5, accent),
        ("TEXTCOLOR", (0, 0), (-1, 0), text_color),
        ("FONTNAME", (0, 0), (0, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (0, 0), 8),
        # General styling
        ("ALIGN", (1, 0), (-1, -1), "CENTER"),
        ("ALIGN", (0, 0), (0, -1), "LEFT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 1), (-1, -1), 7),
        ("TEXTCOLOR", (0, 1), (-1, -1), text_color),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 2),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2),
    ]

    # Style specific row types
    for row_idx, row_type in enumerate(row_types):
        if row_type == "location_header":
            style_commands.extend(
                [
                    ("BACKGROUND", (0, row_idx), (-1, row_idx), surface),
                    ("FONTNAME", (0, row_idx), (-1, row_idx), "Helvetica-Bold"),
                    ("SPAN", (0, row_idx), (-1, row_idx)),
                ]
            )
        elif row_type == "extra":
            style_commands.extend(
                [
                    ("LINEABOVE", (0, row_idx), (-1, row_idx), 1, accent),
                    ("FONTNAME", (0, row_idx), (0, row_idx), "Helvetica-Oblique"),
                ]
            )
        elif row_type == "total":
            style_commands.extend(
                [
                    ("BACKGROUND", (0, row_idx), (-1, row_idx), surface),
                    ("LINEABOVE", (0, row_idx), (-1, row_idx), 1.5, accent),
                    ("TEXTCOLOR", (0, row_idx), (-1, row_idx), text_accent),
                    ("FONTNAME", (0, row_idx), (-1, row_idx), "Helvetica-Bold"),
                ]
            )

    table.setStyle(TableStyle(style_commands))

    story.append(table)
    doc.build(story)

    pdf_value = pdf_buffer.getvalue()
    pdf_buffer.close()

    response = HttpResponse(pdf_value, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
