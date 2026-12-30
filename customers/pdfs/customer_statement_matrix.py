"""
PDF generator for customer order matrix:

- Rows: products (sorted by SKU)
- Columns: pickup_date
- Cell value: total line amount incl. VAT per product per pickup_date
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any

from django.http import HttpResponse

from customers.models import Address, Customer
from orders.models import Order
from orders.pdf._escape import para_text
from orders.utils import get_pakbon_number
from products.models import Product


def _sku_sort_key(product: Product) -> tuple[int, int | str]:
    """
    Sort key for SKUs with the following rules:

    - Numeric SKUs: sort by integer value (preserve leading zeros for display)
    - Non-numeric SKUs: sort lexicographically after numeric SKUs
    - Missing/empty SKUs: sort last
    """
    raw = (product.sku or "").strip()
    if not raw:
        # Missing -> last
        return (2, "")

    # Pure numeric -> sort by integer value
    if raw.isdigit():
        try:
            return (0, int(raw))
        except ValueError:
            # Fallback to string sort if int conversion fails unexpectedly
            return (1, raw)

    # Non-numeric string
    return (1, raw)


def build_customer_matrix_data(
    orders: list[Order],
) -> tuple[list[Product], list[date], dict[int, dict[date, Decimal]], Decimal, Decimal]:
    """
    Build matrix data for the customer statement.

    Dataset:
    - Takes orders for a single customer within a period.
    - Groups order lines per pickup_date.

    Pricing source (critical):
    - Uses OrderLine.line_total_incl_vat for all cell values
      (same source as packing slips).
    - For order-level totals, uses Order.total_incl_vat.

    Returns:
        products:
            Ordered list of Product instances, sorted by SKU using _sku_sort_key.
        pickup_dates:
            Sorted list (ascending) of pickup_date values present in the orders.
        amounts_by_product_and_date:
            Nested mapping {product_id: {pickup_date: total_incl_vat}}.
        period_total_from_lines:
            Sum of all line_total_incl_vat over the included orders.
        period_total_from_orders:
            Sum of order.total_incl_vat over the same orders.
    """
    from collections import defaultdict

    products_by_id: dict[int, Product] = {}
    pickup_dates_set = set()
    amounts_by_product_and_date: dict[int, dict[date, Decimal]] = defaultdict(
        lambda: defaultdict(lambda: Decimal("0.00"))
    )

    period_total_from_lines = Decimal("0.00")
    period_total_from_orders = Decimal("0.00")

    for order in orders:
        if not order.pickup_date:
            # For robustness: orders in this export are expected to have pickup_date,
            # but we guard against None so the matrix logic doesn't break.
            continue

        pickup = order.pickup_date
        pickup_dates_set.add(pickup)
        period_total_from_orders += order.total_incl_vat

        # Use the same VAT-inclusive pricing as packing slips:
        # iterate over order lines and sum line_total_incl_vat.
        for line in order.lines.select_related("product").all():
            product = line.product
            if product is None:
                # Vrije regel: een per-product-matrix kent geen product-kolom.
                # Weergave van vrije regels op het klantoverzicht is een latere beslissing.
                continue
            products_by_id.setdefault(product.id, product)

            line_total_incl_vat = line.line_total_incl_vat
            amounts_by_product_and_date[product.id][pickup] += line_total_incl_vat
            period_total_from_lines += line_total_incl_vat

    # Sort products by SKU according to the specified rules
    products: list[Product] = sorted(products_by_id.values(), key=_sku_sort_key)
    pickup_dates: list[date] = sorted(pickup_dates_set)

    return (
        products,
        pickup_dates,
        amounts_by_product_and_date,
        period_total_from_lines,
        period_total_from_orders,
    )


def build_customer_order_matrix_data(
    orders: list[Order],
) -> tuple[
    list[Product],
    list[Order],
    dict[int, dict[int, int]],
    dict[int, dict[Decimal, int]],
    dict[int, Decimal],
    dict[int, int],
    dict[int, Decimal],
    int,
    Decimal,
]:
    """
    Build matrix data grouped per ORDER (packing slip), used for the PDF export.

    Pricing source (critical):
    - Uses OrderLine.line_total_incl_vat for all monetary values
      (same source as packing slips).
    - Order totals are computed as sum(line_total_incl_vat) per order.
    """
    from collections import defaultdict

    def _order_sort_key(order: Order) -> tuple[date, str]:
        pickup = order.pickup_date or date.min
        order_num = order.order_number or ""
        return (pickup, order_num)

    orders_sorted: list[Order] = sorted(orders, key=_order_sort_key)

    products_by_id: dict[int, Product] = {}
    quantities_by_product_and_order: dict[int, dict[int, int]] = defaultdict(
        lambda: defaultdict(int)
    )
    product_unit_price_counts: dict[int, dict[Decimal, int]] = defaultdict(lambda: defaultdict(int))
    product_line_total_sum: dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))

    order_total_qty: dict[int, int] = defaultdict(int)
    order_total_amount: dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))

    grand_total_qty = 0
    grand_total_amount = Decimal("0.00")

    for order in orders_sorted:
        if not order.pickup_date:
            # Skip orders without pickup_date for robustness
            continue

        order_qty = 0
        order_amount = Decimal("0.00")

        for line in order.lines.select_related("product").all():
            qty = line.quantity or 0
            if qty <= 0:
                continue

            product = line.product
            if product is None:
                # Vrije regel: een per-product-matrix kent geen product-kolom.
                # Weergave van vrije regels op het klantoverzicht is een latere beslissing.
                continue
            products_by_id.setdefault(product.id, product)

            # Quantities per product per order
            quantities_by_product_and_order[product.id][order.id] += qty

            # Monetary values from the same source as packing slips
            line_total_incl_vat = line.line_total_incl_vat
            product_line_total_sum[product.id] += line_total_incl_vat

            # Unit price incl. VAT derived from line totals (packing slip logic)
            unit_price_incl = (line_total_incl_vat / qty).quantize(Decimal("0.01"))
            product_unit_price_counts[product.id][unit_price_incl] += qty

            order_qty += qty
            order_amount += line_total_incl_vat

        if order_qty > 0 or order_amount != Decimal("0.00"):
            order_total_qty[order.id] += order_qty
            order_total_amount[order.id] += order_amount
            grand_total_qty += order_qty
            grand_total_amount += order_amount

    products: list[Product] = sorted(products_by_id.values(), key=_sku_sort_key)

    return (
        products,
        orders_sorted,
        quantities_by_product_and_order,
        product_unit_price_counts,
        product_line_total_sum,
        order_total_qty,
        order_total_amount,
        grand_total_qty,
        grand_total_amount,
    )


def _sanitize_filename_component(value: str) -> str:
    r"""
    Sanitize a string for safe use in filenames:
    - Remove forbidden characters: / \ : * ? " < > |
    - Collapse whitespace to single hyphens
    - Trim leading/trailing whitespace and hyphens
    """
    # Replace forbidden characters with space
    value = re.sub(r'[\/\\:\*\?"<>|]+', " ", value)
    # Collapse whitespace to single spaces
    value = re.sub(r"\s+", " ", value.strip())
    # Replace spaces with hyphens
    value = value.replace(" ", "-")
    # Collapse multiple hyphens
    value = re.sub(r"-{2,}", "-", value)
    # Trim leading/trailing hyphens
    value = value.strip("-")
    return value or "export"


def get_customer_display_company(customer: Customer) -> str | None:
    """
    Determine the display company name for a customer.

    Single source of truth:
    - If Customer has an explicit company field, prefer that (not present yet).
    - Otherwise, fall back to the primary/default billing Address.company.

    We explicitly do NOT derive this from orders, email, or billing_name.
    """
    # Future-proof: if we ever add a company field on Customer, prefer it here.
    company = getattr(customer, "company", "") or ""
    company = company.strip()
    if company:
        return company

    # Fallback: billing address company, if present
    try:
        billing = customer.addresses.filter(kind=Address.KIND_BILLING).first()
    except Exception:
        billing = None

    if billing:
        billing_company = (billing.company or "").strip()
        if billing_company:
            return billing_company

    return None


def build_customer_statement_filename(
    customer: Customer,
    start_date: date,
    end_date: date,
) -> str:
    """
    Build the customer statement matrix filename.

    - Prefers company display name when available.
    - Falls back to customer.name when company is empty.
    - Uses the same sanitisation and date formatting as before.
    """
    display_company = get_customer_display_company(customer)
    base_name = display_company or customer.name

    safe_name = _sanitize_filename_component(base_name)
    start_str = start_date.strftime("%d-%m-%Y")
    end_str = end_date.strftime("%d-%m-%Y")
    return f"{safe_name}-periode-{start_str}-tot-{end_str}.pdf"


def customer_statement_pdf_in_language(
    customer: Customer,
    orders: list[Order],
    start_date: date,
    end_date: date,
    *,
    language: str,
) -> HttpResponse:
    """Klantoverzicht-PDF onder een expliciete taal (COMMIT_85).

    Een handmatige print uit de backoffice volgt de werktaal van de medewerker; de
    klantvoorkeur verandert er niet door. De actieve taal van het request wordt daarna
    hersteld. Aantallen, bedragen en de onraadbare bestandsnaam blijven gelijk.
    """
    from django.utils import translation

    with translation.override(language):
        return build_customer_statement_matrix_pdf_response(customer, orders, start_date, end_date)


def build_customer_statement_matrix_pdf_response(
    customer: Customer,
    orders: list[Order],
    start_date: date,
    end_date: date,
) -> HttpResponse:
    """
    Build a PDF HttpResponse showing a matrix:

    - Rows: products (SKU, name)
    - Left: SKU | Product | Unit price (incl. BTW)
    - Middle: one column per order (packing slip) with qty per product
    - Right: Total qty (period) | Total amount (incl. BTW, period)
    """
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    (
        products,
        orders_sorted,
        quantities_by_product_and_order,
        product_unit_price_counts,
        product_line_total_sum,
        order_total_qty,
        order_total_amount,
        grand_total_qty,
        grand_total_amount,
    ) = build_customer_order_matrix_data(orders)

    from io import BytesIO

    pdf_buffer = BytesIO()
    doc = SimpleDocTemplate(
        pdf_buffer,
        pagesize=landscape(A4),
        leftMargin=36,
        rightMargin=36,
        topMargin=48,
        bottomMargin=48,
    )

    styles = getSampleStyleSheet()
    story = []

    # Header
    display_company = get_customer_display_company(customer)
    if display_company:
        title = f"Specificatie {display_company}"
    else:
        title = "Specificatie"
    period = f"Periode: {start_date.strftime('%d/%m/%Y')} t/m {end_date.strftime('%d/%m/%Y')}"
    story.append(Paragraph(para_text(title), styles["Title"]))
    story.append(Paragraph(f"Besteld door: {para_text(customer.name)}", styles["Normal"]))
    story.append(Paragraph(period, styles["Normal"]))
    story.append(Spacer(1, 12))

    if not orders:
        story.append(Paragraph("Geen orders in deze periode.", styles["Normal"]))
        doc.build(story)
        pdf_value = pdf_buffer.getvalue()
        pdf_buffer.close()

        response = HttpResponse(pdf_value, content_type="application/pdf")
        filename = build_customer_statement_filename(customer, start_date, end_date)
        response["Content-Disposition"] = f'inline; filename="{filename}"'
        return response

    # Header row
    header_row: list[Any] = ["SKU", "Product", "Prijs (incl. BTW)"]
    for order in orders_sorted:
        pickup_str = order.pickup_date.strftime("%d/%m/%Y") if order.pickup_date else ""
        pakbon_number = get_pakbon_number(order)
        header_row.append(f"{pakbon_number}\n{pickup_str}")
    header_row.append("Totaal (periode)")
    header_row.append("Totaal (incl. BTW)")

    table_data = [header_row]

    # Product rows
    for product in products:
        product_id = product.id
        product_cell = Paragraph(para_text(product.name), styles["Normal"])
        sku_value = (product.sku or "").strip()

        unit_price_counts = product_unit_price_counts.get(product_id, {})
        if not unit_price_counts:
            unit_price_text = ""
            product_has_var_price = False
            unit_price_mode: Decimal | None = None
        else:
            unit_price_mode = max(unit_price_counts.items(), key=lambda kv: kv[1])[0]
            product_has_var_price = len(unit_price_counts) > 1
            unit_price_text = "VAR" if product_has_var_price else f"€ {unit_price_mode:.2f}"

        row_cells = [sku_value, product_cell, unit_price_text]

        product_total_qty = 0
        for order in orders_sorted:
            qty = quantities_by_product_and_order.get(product_id, {}).get(order.id, 0)
            product_total_qty += qty
            row_cells.append(str(qty) if qty else "")

        # Total qty (period)
        row_cells.append(str(product_total_qty) if product_total_qty else "")

        # Total amount (period, incl. VAT)
        if product_has_var_price:
            product_total_amount = product_line_total_sum.get(product_id, Decimal("0.00"))
        else:
            if product_total_qty and unit_price_mode is not None:
                product_total_amount = (unit_price_mode * product_total_qty).quantize(
                    Decimal("0.01")
                )
            else:
                product_total_amount = Decimal("0.00")

        row_cells.append(f"€ {product_total_amount:.2f}" if product_total_amount else "")
        table_data.append(row_cells)

    # Bottom footer rows:
    # 1) "TOTAAL PRODUCT" - quantities only
    # 2) "TOTAAL PRIJS"   - amounts only

    # Row 1: quantities
    # Shift label two columns to the right (into the third column)
    total_product_row: list[Any] = ["", "", "Totaal Product"]
    for order in orders_sorted:
        qty = order_total_qty.get(order.id, 0)
        total_product_row.append(str(qty) if qty else "")
    # Grand total qty in the "Total qty (periode)" column
    total_product_row.append(str(grand_total_qty) if grand_total_qty else "")
    # Leave grand total amount column empty on this row
    total_product_row.append("")
    table_data.append(total_product_row)

    # Row 2: amounts
    # Shift label two columns to the right (into the third column)
    total_price_row: list[Any] = ["", "", "Totaal Prijs"]
    for order in orders_sorted:
        amount = order_total_amount.get(order.id, Decimal("0.00"))
        total_price_row.append(f"€ {amount:.2f}" if amount else "")
    # Leave total qty column empty on this row
    total_price_row.append("")
    # Grand total amount in the "Total amount (incl. BTW)" column
    total_price_row.append(f"€ {grand_total_amount:.2f}" if grand_total_amount else "")
    table_data.append(total_price_row)

    # Sanity check: grand_total_amount == sum of per-order totals
    if orders_sorted:
        sum_order_totals = sum(order_total_amount.values(), Decimal("0.00"))
        assert (
            grand_total_amount == sum_order_totals
        ), "Customer statement matrix grand_total_amount mismatch with sum of order totals"

    # Create table (landscape)
    total_width = 780  # approx landscape A4 width minus margins
    sku_col_width = 60
    product_col_width = 260
    unit_price_col_width = 80
    total_qty_col_width = 70
    total_amount_col_width = 100

    fixed_width = (
        sku_col_width
        + product_col_width
        + unit_price_col_width
        + total_qty_col_width
        + total_amount_col_width
    )
    remaining = total_width - fixed_width
    order_col_count = len(orders_sorted) or 1
    order_col_width = remaining / order_col_count

    col_widths = (
        [sku_col_width, product_col_width, unit_price_col_width]
        + [order_col_width] * len(orders_sorted)
        + [total_qty_col_width, total_amount_col_width]
    )

    table = Table(table_data, colWidths=col_widths)

    # Styling aligned with packing slip tables:
    # - Header background: --color-surface (#f5f1eb)
    # - Header bottom border + totals top border: --color-accent (#c9a961)
    # - Totals background: --color-surface (#f5f1eb)
    # - Totals text color: --color-accent-dark (#a6893f)
    header_bg = colors.HexColor("#f5f1eb")
    accent_color = colors.HexColor("#c9a961")
    totals_bg = colors.HexColor("#f5f1eb")
    totals_text_color = colors.HexColor("#a6893f")

    # Indices for totals rows
    last_row_index = len(table_data) - 1
    second_last_row_index = last_row_index - 1

    style_commands = [
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
        ("LINEBELOW", (0, 0), (-1, 0), 1.5, accent_color),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.black),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
    ]

    # Totals rows background + top border + text color
    style_commands.extend(
        [
            ("BACKGROUND", (0, second_last_row_index), (-1, second_last_row_index), totals_bg),
            ("BACKGROUND", (0, last_row_index), (-1, last_row_index), totals_bg),
            (
                "LINEABOVE",
                (0, second_last_row_index),
                (-1, second_last_row_index),
                1.5,
                accent_color,
            ),
            ("TEXTCOLOR", (0, second_last_row_index), (-1, last_row_index), totals_text_color),
        ]
    )

    table.setStyle(TableStyle(style_commands))

    story.append(table)

    doc.build(story)
    pdf_value = pdf_buffer.getvalue()
    pdf_buffer.close()

    response = HttpResponse(pdf_value, content_type="application/pdf")
    filename = build_customer_statement_filename(customer, start_date, end_date)
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response
