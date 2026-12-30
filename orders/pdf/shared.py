"""
Shared PDF building blocks for orders (packing slips, invoices, etc.).

Extracted from packing_slip_reportlab.py to enable reuse across PDF renderers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import OrderLine

from django.utils.translation import gettext
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image,
    Paragraph,
    Table,
    TableStyle,
)

from orders.pdf._escape import para_text
from orders.pdf.fonts import FONT, FONT_BOLD, FONT_MEDIUM

# Page dimensions
A5_WIDTH = 148 * mm
A5_HEIGHT = 210 * mm
A4_WIDTH = 210 * mm
A4_HEIGHT = 297 * mm

# Margins
MARGIN_TOP = 10 * mm
MARGIN_BOTTOM = 10 * mm
MARGIN_LEFT = 10 * mm
MARGIN_RIGHT = 10 * mm


def line_display_name(line: OrderLine) -> str:
    """Weergavenaam van een orderregel: productnaam, of het vrije label voor een
    product-loze regel (None-veilig). Gedeeld door de pakbon-renderers."""
    return line.product.name if line.product else (line.line_description or "")


@dataclass(frozen=True)
class PDFColors:
    """Immutable color set for PDF generation. Loaded once per PDF."""

    accent: colors.HexColor
    accent_light: colors.HexColor
    text_accent: colors.HexColor
    background: colors.HexColor
    background_light: colors.HexColor
    background_dark: colors.HexColor
    text: colors.HexColor
    text_light: colors.HexColor
    border: colors.HexColor
    border_light: colors.HexColor


def _ensure_warm_bg(hex_color: str) -> str:
    """Ensure a background color has minimum warmth for print.

    Derived palette can produce cool greys when accent saturation is low.
    For printed documents, a warm beige reads better than a cool grey.
    If the color's saturation is too low (< 5%), nudge it toward warm beige.
    """
    r = int(hex_color[1:3], 16)
    g = int(hex_color[3:5], 16)
    b = int(hex_color[5:7], 16)
    max_c = max(r, g, b)
    min_c = min(r, g, b)
    # Saturation check (simplified): if nearly grey, use warm beige fallback
    if max_c - min_c < 8 and max_c > 200:
        return "#f5f1eb"
    return hex_color


def load_colors(tenant: Tenant | None = None) -> PDFColors:
    """Load PDF colors from BrandKit for the given tenant.

    Args:
        tenant: The tenant to load colors for. Required in production.
                None allowed only for backwards compatibility during migration.
    """
    from branding import services_packbon as _pb
    from branding.models import BrandKit

    kit = BrandKit.load(tenant=tenant)
    return PDFColors(
        accent=colors.HexColor(_pb.packbon_color_accent(kit)),
        accent_light=colors.HexColor(_pb.packbon_color_accent_light(kit)),
        text_accent=colors.HexColor(_pb.packbon_color_text_accent(kit)),
        background=colors.HexColor(_pb.packbon_color_background(kit)),
        background_light=colors.HexColor(_pb.packbon_color_background_light(kit)),
        background_dark=colors.HexColor(_ensure_warm_bg(_pb.packbon_color_background_dark(kit))),
        text=colors.HexColor(_pb.packbon_color_text(kit)),
        text_light=colors.HexColor(_pb.packbon_color_text_light(kit)),
        border=colors.HexColor(_pb.packbon_color_border(kit)),
        border_light=colors.HexColor(_pb.packbon_color_border_light(kit)),
    )


def get_page_size(paper_size: str) -> tuple[float, float]:
    """Get page (width, height) in points."""
    if paper_size == "A4":
        return A4_WIDTH, A4_HEIGHT
    return A5_WIDTH, A5_HEIGHT


def build_panel(
    table_data: list[list[Any]],
    col_widths: list[float],
    c: PDFColors,
    band_w: float = 1 * mm,
) -> Table:
    """Gold band panel - herbruikbaar voor adresblok, producttabel, betaalblok."""
    t = Table(table_data, colWidths=col_widths)
    t.setStyle(
        TableStyle(
            [
                # Rounded panel clipping
                ("ROUNDEDCORNERS", (6, 6, 6, 6)),
                # Backgrounds: gold band + beige panel
                ("BACKGROUND", (0, 0), (0, -1), c.accent),
                ("BACKGROUND", (1, 0), (-1, -1), c.background_dark),
                # Band has no padding
                ("LEFTPADDING", (0, 0), (0, -1), 0),
                ("RIGHTPADDING", (0, 0), (0, -1), 0),
                ("TOPPADDING", (0, 0), (0, -1), 0),
                ("BOTTOMPADDING", (0, 0), (0, -1), 0),
                # Content padding
                ("LEFTPADDING", (1, 0), (-1, -1), 12),
                ("RIGHTPADDING", (1, 0), (-1, -1), 12),
                ("TOPPADDING", (1, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (1, 0), (-1, -1), 10),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    return t


def _normalize_bakery_settings(raw: Any) -> dict[str, Any]:
    """Normaliseer BakerySettings (model of al-dict) naar een plain dict."""
    if isinstance(raw, dict):
        return raw
    return {f.name: getattr(raw, f.name, "") for f in raw._meta.fields}


def _truncate_line(s: str, max_len: int) -> str:
    s = (s or "").strip()
    if len(s) <= max_len:
        return s
    return s[: max(0, max_len - 1)].rstrip() + "…"


def _wrap_at(s: str, n: int) -> str:
    """Hard wrap each input line at n chars (keeps the header blocks from creeping inward)."""
    if not s:
        return ""
    out: list[str] = []
    for raw in str(s).splitlines():
        line = raw.strip()
        if not line:
            out.append("")
            continue
        while len(line) > n:
            out.append(line[:n])
            line = line[n:]
        out.append(line)
    return "\n".join(out)


def _company_block_raw_lines(
    packbon_company_block: str | None, bakery_settings: dict[str, Any]
) -> list[tuple[str, bool]]:
    """(ruwe tekst, wel-of-niet-bold) per regel van het bedrijfsblokje linksboven.

    Ruwe waarden - afkappen en escapen gebeurt door de caller, in die
    volgorde (een al-geescapete "&amp;" afkappen kan een entity middendoor
    knippen en Paragraph() laten crashen, R4).
    """
    if packbon_company_block:
        return [(line, i == 0) for i, line in enumerate(packbon_company_block.split("\n")) if line]

    raw: list[tuple[str, bool]] = []
    bakery_name = bakery_settings.get("bakery_name", "")
    if bakery_name:
        raw.append((bakery_name, True))
    raw.append((bakery_settings.get("address_line1", ""), False))
    if bakery_settings.get("address_line2"):
        raw.append((bakery_settings["address_line2"], False))
    city_line = f"{bakery_settings.get('postcode', '')} {bakery_settings.get('city', '')}".strip()
    if city_line:
        raw.append((city_line, False))
    if bakery_settings.get("phone"):
        raw.append((gettext("Tel: %(telefoon)s") % {"telefoon": bakery_settings["phone"]}, False))
    if bakery_settings.get("email"):
        raw.append((gettext("Email: %(email)s") % {"email": bakery_settings["email"]}, False))
    return raw


def _build_left_company_lines(
    packbon_company_block: str | None, bakery_settings: dict[str, Any]
) -> list[str]:
    """Escapete, evt. bold-gewrapte regels voor het linker header-blokje (R4)."""
    left_lines = []
    for text, bold in _company_block_raw_lines(packbon_company_block, bakery_settings):
        if not text:
            continue
        escaped = para_text(_truncate_line(text, 52))
        left_lines.append(f"<b>{escaped}</b>" if bold else escaped)
    return left_lines


def _build_right_header_text(footer_text: str, header_text_2: str) -> str:
    """Escapete `<br/>`-tekst voor het rechter header-blokje (BrandKit-teksten, R4)."""
    right_parts = [t for t in [footer_text, header_text_2] if t and t.strip()]
    right_text = "\n\n".join(right_parts)
    wrapped_raw = _wrap_at(right_text, 22)
    return "<br/>".join(para_text(line) for line in wrapped_raw.split("\n"))


def _build_default_meta_lines(context: dict[str, Any]) -> list[str]:
    """Standaard pakbon-metaregels (leverdatum/tijdsblok/pakbonnr), geescaped (R4).

    Labels in de actieve taal: de pakbonrenderer draait onder de ordertaal (65T007).
    """
    meta_lines = []
    pickup_date = context.get("pickup_date")
    if pickup_date:
        label = para_text(gettext("Leverdatum:"))
        meta_lines.append(f"<b>{label}</b> {pickup_date.strftime('%d/%m/%Y')}")
    pickup_time_window = context.get("pickup_time_window", "")
    if pickup_time_window:
        label = para_text(gettext("Tijdsblok:"))
        meta_lines.append(f"<b>{label}</b> {para_text(pickup_time_window)}")
    pakbon_number = context.get("pakbon_number", "")
    if pakbon_number:
        label = para_text(context.get("nummer_label") or gettext("Pakbon nr:"))
        meta_lines.append(f"<b>{label}</b> {para_text(pakbon_number)}")
    return meta_lines


def build_header_table(
    context: dict[str, Any],
    width: float,
    c: PDFColors,
    doc_title: str | None = None,
    meta_lines: list[str] | None = None,
) -> Table:
    """Build header table with logo, title, and meta info.

    Zonder `doc_title` is het een pakbon: titel in de actieve (pakbon)taal (65T007).
    """
    if doc_title is None:
        doc_title = gettext("Pakbon")

    # Get logo path if available
    logo_path = context.get("packbon_logo_path") or context.get("bakery_logo_path")
    bakery_settings = _normalize_bakery_settings(context.get("bakery_settings", {}))

    left_lines = _build_left_company_lines(context.get("packbon_company_block"), bakery_settings)
    right_text_wrapped = _build_right_header_text(
        context.get("packbon_footer_text") or "", context.get("packbon_header_text_2", "")
    )

    mini_fs = 6

    mini_left_style = ParagraphStyle(
        "header_left_mini",
        fontName=FONT,
        fontSize=mini_fs,
        textColor=c.text,
        leading=mini_fs * 1.4,
        wordWrap="CJK",  # allow breaking long tokens (emails/URLs) if needed
    )
    mini_right_style = ParagraphStyle(
        "header_right_mini",
        fontName=FONT,
        fontSize=mini_fs,
        textColor=c.text,
        leading=mini_fs * 1.4,
        alignment=TA_RIGHT,
        wordWrap="CJK",
    )
    left_mini = (
        Paragraph("<br/>".join([line for line in left_lines if line]), mini_left_style)
        if left_lines
        else ""
    )
    right_mini = Paragraph(right_text_wrapped, mini_right_style) if right_text_wrapped else ""

    # Header data
    header_data = []
    # BrandKit.packbon_logo_groot: logo op een eigen rij (span over de drie
    # kolommen), met een eigen 22/56/22-verdeling en max. 30 mm hoog.
    logo_groot = bool(context.get("packbon_logo_groot"))
    side_frac = 0.22

    # Logo (if available) — centered, modest size, keep aspect ratio
    if logo_path:
        try:
            pad = 8  # points; we also reuse this for table padding
            if logo_groot:
                logo_col_w = width * (1 - 2 * side_frac)
                max_w = max(1, logo_col_w - (2 * pad))
                max_h = 30 * mm
            else:
                logo_col_w = width * 0.2
                max_w = min(41 * mm, max(1, logo_col_w - (2 * pad)))
                max_h = 14.4 * mm  # ~20% bigger

            try:
                from reportlab.lib.utils import ImageReader

                iw, ih = ImageReader(logo_path).getSize()
                if iw and ih:
                    scale = min(max_w / float(iw), max_h / float(ih))
                    img = Image(logo_path, width=float(iw) * scale, height=float(ih) * scale)
                else:
                    img = Image(logo_path, width=max_w, height=max_h)
            except Exception:
                img = Image(logo_path, width=max_w, height=max_h)

            img.hAlign = "CENTER"
            if logo_groot:
                logo_row = Table(
                    [[left_mini, img, right_mini]],
                    colWidths=[width * side_frac, logo_col_w, width * side_frac],
                )
                logo_row.setStyle(
                    TableStyle(
                        [
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("ALIGN", (1, 0), (1, 0), "CENTER"),
                            ("LEFTPADDING", (0, 0), (-1, -1), 0),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                        ]
                    )
                )
                header_data.append([logo_row, "", ""])
            else:
                header_data.append([left_mini, img, right_mini])
        except Exception:
            from core.logging import get_logger

            get_logger(__name__).error(
                f"Failed to load logo for packing slip: {logo_path}", exc_info=True
            )
    if not logo_path and (left_mini or right_mini):
        header_data.append([left_mini, "", right_mini])

    # Title (spaced uppercase) + subtitle (company name in accent)
    spaced_title = "&nbsp;".join(list(doc_title.upper()))
    title_parts = [
        Paragraph(
            f"<b>{spaced_title}</b>",
            ParagraphStyle("title", fontName=FONT_BOLD, fontSize=14, textColor=c.text, leading=18),
        ),
    ]
    # Subtitle: recipient company or person name (klantveld, R4: eerst escapen)
    subtitle_name = context.get("recipient_company") or context.get("recipient_person") or ""
    if subtitle_name:
        title_parts.append(
            Paragraph(
                para_text(subtitle_name),
                ParagraphStyle(
                    "subtitle",
                    fontName=FONT_MEDIUM,
                    fontSize=9,
                    textColor=c.text_accent,
                    leading=12,
                ),
            ),
        )

    # Build meta lines: use provided list, or fall back to pakbon defaults
    if meta_lines is None:
        meta_lines = _build_default_meta_lines(context)

    meta = Paragraph(
        "<br/>".join(meta_lines),
        ParagraphStyle("meta", fontName=FONT, fontSize=9, textColor=c.text, alignment=TA_RIGHT),
    )

    # Title block: stack title + subtitle, then accent line via LINEBELOW
    title_block = Table([[p] for p in title_parts], colWidths=[width * 0.4])
    title_block.setStyle(
        TableStyle(
            [
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )

    header_data.append([title_block, "", meta])

    table = Table(header_data, colWidths=[width * 0.4, width * 0.2, width * 0.4])
    table.setStyle(
        TableStyle(
            [
                ("ALIGN", (0, 0), (-1, -1), "LEFT"),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (0, -1), 0),
                ("LEFTPADDING", (1, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (1, -1), 8),
                ("RIGHTPADDING", (2, 0), (2, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, 0), 5),  # row 0: modest lift (was 8; ~35% closer)
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("ALIGN", (1, 0), (1, 0), "CENTER"),
                # Accent line under the title row (last row)
                ("LINEBELOW", (0, -1), (-1, -1), 2, c.accent),
            ]
        )
    )
    if logo_groot and len(header_data) > 1:
        table.setStyle(
            TableStyle(
                [
                    ("SPAN", (0, 0), (2, 0)),
                    ("RIGHTPADDING", (0, 0), (0, 0), 0),
                ]
            )
        )

    return table
