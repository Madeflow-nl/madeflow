"""
PDF generation service for packing slips using ReportLab.
"""

from __future__ import annotations

import os
from io import BytesIO
from typing import Any

from django.conf import settings
from django.http import HttpResponse

from core.logging import get_logger

logger = get_logger(__name__)

try:
    from pypdf import PdfReader, PdfWriter

    PYPDF_AVAILABLE = True
except ImportError:
    PYPDF_AVAILABLE = False
    logger.warning("pypdf not available. Batch PDF combining will fail.")

# Renderer selection
DEFAULT_PACKING_SLIP_RENDERER = "reportlab"


def _get_packing_slip_renderer_setting() -> str:
    return DEFAULT_PACKING_SLIP_RENDERER


# Preset definitions for products table scaling (font-size in pt, line-height factor, padding in mm)
# These presets ONLY affect the products table (thead + tbody), rest stays identical
PRESETS_A5 = [
    {"name": "P0", "font_size": 10.5, "line_height": 1.20, "padding": 2.2},  # Normal
    {"name": "P1", "font_size": 8.4, "line_height": 1.15, "padding": 1.8},  # -20%
    {"name": "P2", "font_size": 7.4, "line_height": 1.10, "padding": 1.5},  # -30%
    {"name": "P3", "font_size": 6.6, "line_height": 1.05, "padding": 1.2},  # -37%
    {"name": "P4", "font_size": 6.0, "line_height": 1.00, "padding": 1.0},  # -43%
    {"name": "P5", "font_size": 5.5, "line_height": 0.95, "padding": 0.9},  # -48% (emergency)
]

PRESETS_A4 = [
    {"name": "P0", "font_size": 10.5, "line_height": 1.20, "padding": 2.2},  # Normal
    {"name": "P1", "font_size": 9.5, "line_height": 1.18, "padding": 2.0},  # -10%
    {"name": "P2", "font_size": 8.5, "line_height": 1.15, "padding": 1.8},  # -19%
    {"name": "P3", "font_size": 7.5, "line_height": 1.10, "padding": 1.5},  # -29%
    {"name": "P4", "font_size": 6.5, "line_height": 1.05, "padding": 1.2},  # -38%
]


def _get_presets(paper_size: str) -> list[dict[str, Any]]:
    """Get preset list for given paper size."""
    return PRESETS_A5 if paper_size == "A5" else PRESETS_A4


def _build_preset_css(preset: dict[str, Any]) -> str:
    """
    Build CSS string for a preset that applies ONLY to products table.
    Returns CSS that sets font-size, line-height, and padding for .items-table.
    """
    return f"""
/* Preset {preset['name']}: font-size={preset['font_size']}pt, line-height={preset['line_height']}, padding={preset['padding']}mm */
.items-table-wrap .items-table {{
    font-size: {preset['font_size']}pt !important;
    line-height: {preset['line_height']} !important;
}}

.items-table-wrap .items-table thead th {{
    font-size: {preset['font_size']}pt !important;
    line-height: {preset['line_height']} !important;
    padding-top: {preset['padding']}mm !important;
    padding-bottom: {preset['padding']}mm !important;
    padding-left: {preset['padding'] * 0.9}mm !important;
    padding-right: {preset['padding'] * 0.9}mm !important;
}}

.items-table-wrap .items-table tbody td {{
    font-size: {preset['font_size']}pt !important;
    line-height: {preset['line_height']} !important;
    padding-top: {preset['padding']}mm !important;
    padding-bottom: {preset['padding']}mm !important;
    padding-left: {preset['padding'] * 0.9}mm !important;
    padding-right: {preset['padding'] * 0.9}mm !important;
}}
"""


def generate_packing_slip_pdf(context: dict[str, Any], paper_size: str = "A5") -> HttpResponse:
    """
    Generate a PDF packing slip.

    Default renderer: ReportLab.
    """
    # Validate paper size
    if paper_size not in ["A5", "A4"]:
        logger.warning(f"Invalid paper size '{paper_size}', defaulting to A5")
        paper_size = "A5"

    renderer = _get_packing_slip_renderer_setting()

    # Get number of items for debug/info
    order_lines = context.get("order_lines", [])
    n_items = len(order_lines)

    # Add paper_size to context
    context["paper_size"] = paper_size

    # Prepare base context for rendering (once, before any loops)
    media_root = getattr(settings, "MEDIA_ROOT", None)
    if media_root:
        media_root = str(media_root)

    # Update context with absolute file paths for images (once, before any rendering)
    if media_root and os.path.exists(media_root):
        # Update packbon_logo
        if context.get("packbon_logo"):
            logo_field = context["packbon_logo"]
            if logo_field and hasattr(logo_field, "name"):
                logo_path = os.path.join(media_root, logo_field.name)
                if os.path.exists(logo_path):
                    context["packbon_logo_path"] = str(logo_path)
                else:
                    context["packbon_logo_path"] = None
            else:
                context["packbon_logo_path"] = None
        else:
            context["packbon_logo_path"] = None

        # Update bakery_settings.logo
        bakery_settings = context.get("bakery_settings")
        if bakery_settings and hasattr(bakery_settings, "logo") and bakery_settings.logo:
            logo_field = bakery_settings.logo
            if hasattr(logo_field, "name"):
                logo_path = os.path.join(media_root, logo_field.name)
                if os.path.exists(logo_path):
                    context["bakery_logo_path"] = str(logo_path)
                else:
                    context["bakery_logo_path"] = None
            else:
                context["bakery_logo_path"] = None
        else:
            context["bakery_logo_path"] = None

    # Debug mode flag (for templates / renderers that use it)
    if settings.DEBUG:
        context["debug_mode"] = True
        logger.info(
            f"PACKBON_RENDERER_SELECT: renderer={renderer}, paper={paper_size}, items={n_items}"
        )

    # Default (and fallback): ReportLab
    try:
        from .packing_slip_reportlab import generate_packing_slip_pdf_reportlab

        pdf_bytes = generate_packing_slip_pdf_reportlab(context, paper_size=paper_size)
    except Exception as fallback_err:
        logger.error(
            f"Error generating packing slip PDF (ReportLab): {fallback_err}",
            exc_info=True,
        )
        raise RuntimeError(f"Failed to generate PDF: {fallback_err}") from fallback_err

    pakbon_number = context.get("pakbon_number", "pakbon")
    filename = f"pakbon-{pakbon_number}.pdf"

    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    response["X-Packbon-Renderer"] = DEFAULT_PACKING_SLIP_RENDERER
    response["X-Packbon-Paper"] = paper_size
    return response


def _valid_paper_size(paper_size: str) -> str:
    if paper_size not in ["A5", "A4"]:
        logger.warning(f"Invalid paper size '{paper_size}', defaulting to A5")
        return "A5"
    return paper_size


def _check_batch_input(packing_slips: list[dict[str, Any]]) -> None:
    if not packing_slips:
        raise ValueError("No packing slips provided")
    if not PYPDF_AVAILABLE:
        raise RuntimeError(
            "pypdf is not installed. Please install it: pip install pypdf>=3.0.0\n"
            "Or install all requirements: pip install -r requirements.txt"
        )


def _render_batch(packing_slips: list[dict[str, Any]], paper_size: str) -> tuple[bytes, list[Any]]:
    """Render elke pakbon met ReportLab en voeg ze samen met pypdf."""
    media_root = getattr(settings, "MEDIA_ROOT", None)
    if media_root:
        media_root = str(media_root)

    individual_pdfs: list[bytes] = []
    order_logs = []

    # Default ReportLab renderer
    from .packing_slip_reportlab import generate_packing_slip_pdf_reportlab

    for slip_context in packing_slips:
        order = slip_context.get("order")
        order_id = order.id if order else "unknown"

        order_lines = slip_context.get("order_lines", [])
        n_items = len(order_lines)

        slip_context["paper_size"] = paper_size

        # Keep the same absolute image-path enrichment for ReportLab too
        if media_root and os.path.exists(media_root):
            if slip_context.get("packbon_logo"):
                logo_field = slip_context["packbon_logo"]
                if logo_field and hasattr(logo_field, "name"):
                    logo_path = os.path.join(media_root, logo_field.name)
                    slip_context["packbon_logo_path"] = (
                        str(logo_path) if os.path.exists(logo_path) else None
                    )
                else:
                    slip_context["packbon_logo_path"] = None
            else:
                slip_context["packbon_logo_path"] = None

            bakery_settings = slip_context.get("bakery_settings")
            if bakery_settings and hasattr(bakery_settings, "logo") and bakery_settings.logo:
                logo_field = bakery_settings.logo
                if hasattr(logo_field, "name"):
                    logo_path = os.path.join(media_root, logo_field.name)
                    slip_context["bakery_logo_path"] = (
                        str(logo_path) if os.path.exists(logo_path) else None
                    )
                else:
                    slip_context["bakery_logo_path"] = None
            else:
                slip_context["bakery_logo_path"] = None

        if settings.DEBUG:
            slip_context["debug_mode"] = True
            logger.info(f"PACKBON_BATCH_ORDER: order_id={order_id}, items={n_items} (reportlab)")

        pdf_bytes = generate_packing_slip_pdf_reportlab(slip_context, paper_size=paper_size)

        individual_pdfs.append(pdf_bytes)
        order_logs.append({"order_id": order_id, "item_count": n_items})

    # Combine all PDFs into one using pypdf (shared)
    pdf_writer = PdfWriter()

    for pdf_bytes in individual_pdfs:
        pdf_reader = PdfReader(BytesIO(pdf_bytes))
        for page in pdf_reader.pages:
            pdf_writer.add_page(page)

    combined_pdf_buffer = BytesIO()
    pdf_writer.write(combined_pdf_buffer)
    combined_pdf_bytes = combined_pdf_buffer.getvalue()
    combined_pdf_buffer.close()

    return combined_pdf_bytes, order_logs


def batch_packing_slip_bytes(packing_slips: list[dict[str, Any]], paper_size: str = "A5") -> bytes:
    """De pakbonnen als één PDF in bytes (voor de printbatch met labels, verzendkoppeling.md)."""
    paper_size = _valid_paper_size(paper_size)
    _check_batch_input(packing_slips)
    pdf_bytes, _logs = _render_batch(packing_slips, paper_size)
    return pdf_bytes


def generate_batch_packing_slip_pdf(
    packing_slips: list[dict[str, Any]], paper_size: str = "A5"
) -> HttpResponse:
    """
    Generate a combined PDF for multiple packing slips.

    Default renderer: ReportLab (per-order), then combine via pypdf.
    """
    renderer = _get_packing_slip_renderer_setting()
    paper_size = _valid_paper_size(paper_size)
    _check_batch_input(packing_slips)

    try:
        combined_pdf_bytes, order_logs = _render_batch(packing_slips, paper_size)

        from datetime import date

        today = date.today().strftime("%Y%m%d")
        filename = f"pakbonnen-{today}.pdf"

        response = HttpResponse(combined_pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{filename}"'
        response["Cache-Control"] = "no-store"
        response["X-Packbon-Renderer"] = renderer
        response["X-Packbon-Paper"] = paper_size

        if settings.DEBUG:
            response["X-Packbon-Batch"] = "true"
            response["X-Packbon-Count"] = str(len(packing_slips))
            logger.info(
                f"PACKBON_BATCH_COMPLETE: {len(packing_slips)} orders, paper={paper_size}, renderer={renderer}"
            )
            for log in order_logs:
                logger.info(f"  Order {log['order_id']}: {log['item_count']} items")

        return response

    except Exception as err:
        logger.error(f"Error generating batch packing slip PDF: {err}", exc_info=True)
        raise RuntimeError(f"Failed to generate batch PDF: {err}") from err
