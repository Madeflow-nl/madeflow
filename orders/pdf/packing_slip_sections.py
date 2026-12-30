"""Render-helpers voor pakbon-secties.

Pure render-functies die op een reportlab Canvas tekenen. Geen
Django-imports, geen ORM. Houden de god-files
`packing_slip_reportlab.py` (653) en `_v2.py` (382) onder hun
ADR-0001 cap door render-uitbreidingen hierheen te verplaatsen.

Groepering op productcategorie is uit MVP geschrapt (zie tripwire
2026-05-09 in PLAN_PAKBON_SORTERING.md). Daarom alleen footer-helper.
"""

from __future__ import annotations

from typing import Any

from reportlab.lib.units import mm

DEFAULT_FOOTER_FONT_NAME = "Helvetica-Oblique"
DEFAULT_FOOTER_FONT_SIZE = 7


def render_sort_footer(
    canvas_obj: Any,
    sort_label: str,
    *,
    x: float,
    y: float,
    font_name: str = DEFAULT_FOOTER_FONT_NAME,
    font_size: int = DEFAULT_FOOTER_FONT_SIZE,
    fill_color: Any = None,
) -> None:
    """Render "Gesorteerd op: <label>" als kleine voettekst.

    No-op als sort_label leeg is (caller hoeft niet zelf te checken).

    Args:
        canvas_obj: reportlab Canvas instance (uit doc.build callback).
        sort_label: complete tekst, bv. "Gesorteerd op: SKU oplopend".
            Lege string -> geen render.
        x: x-coordinaat in points (links = 0).
        y: y-coordinaat in points (onder = 0).
        font_name: reportlab font-naam. Default: italic Helvetica.
        font_size: in points. Default: 7 (klein, niet-opdringerig).
        fill_color: optionele reportlab.lib.colors.Color voor tekst.
            Default: gebruikt huidige canvas-fill (meestal zwart).
    """
    if not sort_label:
        return

    canvas_obj.saveState()
    try:
        canvas_obj.setFont(font_name, font_size)
        if fill_color is not None:
            canvas_obj.setFillColor(fill_color)
        canvas_obj.drawString(x, y, sort_label)
    finally:
        canvas_obj.restoreState()


# Default y-positie voor footer-text: net boven de bottom-margin, onder
# de bestaande _build_footer table die op 6mm vanaf de onderkant zit.
# Caller mag overriden via expliciete y-parameter.
DEFAULT_FOOTER_Y_MM = 2.0


def default_footer_y(margin_bottom_mm: float = 0.0) -> float:
    """Conventie-y voor sort-footer: 2mm vanaf de onderrand."""
    return float((margin_bottom_mm + DEFAULT_FOOTER_Y_MM) * mm)
