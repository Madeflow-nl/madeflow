"""Kop en voet van de productielijst, getekend op elk blad.

De kop volgt het werkvel: klein logo op dezelfde hoogte, de naam van de bakkerij en
een accentlijn eronder. Links de titel, rechts de periode en het tijdstip van de
stand. De voet noemt de bakkerij en het bladnummer, zodat een los blad weet waar het
bij hoort. Het logo wordt één keer per pdf geladen, niet per blad.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth

from branding.services_packbon import get_packbon_logo
from core.logging import get_logger
from core.models import Tenant
from orders.pdf.fonts import FONT, FONT_BOLD
from orders.pdf.shared import PDFColors
from production.pdfs.bereiding_v2_werkvel_header import ACCENT_RULE, LOGO_H

logger = get_logger(__name__)

MARGIN = 12 * mm
# Strook boven de tabel: logo, titel en naam, accentlijn en wat lucht.
HEADER_BLOCK_HEIGHT = 14 * mm
# Strook onder de tabel: dunne lijn en één regel tekst.
FOOTER_BLOCK_HEIGHT = 6 * mm
# Een liggend logo mag de kop niet vullen.
LOGO_MAX_W = 40 * mm
TITLE = "Productielijst"
TITLE_SIZE = 18.0
PERIOD_SIZES = (11.0, 10.0, 9.0, 8.0)
SMALL_SIZE = 9.0
FOOTER_SIZE = 8.0
GAP = 3 * mm


@dataclass(frozen=True)
class Kop:
    """Wat er op elk blad in de kop en de voet staat."""

    bakery: str
    period: str
    stamp: str
    logo: ImageReader | None = None
    logo_w: float = 0.0
    logo_h: float = 0.0


def fit_text(text: str, font: str, size: float, width: float) -> str:
    """Kort een tekst in tot hij in de breedte past, zodat hij één regel blijft."""
    if stringWidth(text, font, size) <= width:
        return text
    while text and stringWidth(text + "…", font, size) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _load_logo(tenant: Tenant) -> tuple[ImageReader, float, float] | None:
    """Het logo van deze bakkerij met zijn maat op het blad; None als het er niet is.

    Een bestand dat niet te lezen is geeft een blad zonder logo, geen fout.
    """
    logo = get_packbon_logo(tenant)
    if not logo:
        return None
    try:
        with logo.open("rb") as bestand:
            data = bestand.read()
        reader = ImageReader(BytesIO(data))
        width, height = reader.getSize()
        if not width or not height:
            return None
        scale = min(LOGO_H / float(height), LOGO_MAX_W / float(width))
        return reader, float(width) * scale, float(height) * scale
    except Exception:
        logger.warning("Logo voor de productielijst kon niet gelezen worden", exc_info=True)
        return None


def build_kop(tenant: Tenant, *, period: str, stamp: str) -> Kop:
    """Verzamel de kopgegevens; hier wordt het logo geladen, één keer per pdf."""
    bakery = tenant.name or "Bakkerij"
    logo = _load_logo(tenant)
    if logo is None:
        return Kop(bakery=bakery, period=period, stamp=stamp)
    reader, logo_w, logo_h = logo
    return Kop(bakery=bakery, period=period, stamp=stamp, logo=reader, logo_w=logo_w, logo_h=logo_h)


def _draw_header(canvas: Any, kop: Kop, c: PDFColors, page_w: float, page_h: float) -> None:
    right = page_w - MARGIN
    line_y = page_h - MARGIN - HEADER_BLOCK_HEIGHT + 2 * mm
    lower_y = line_y + 2.5 * mm
    upper_y = lower_y + 4.4 * mm
    x = MARGIN
    if kop.logo is not None:
        canvas.drawImage(
            kop.logo, x, line_y + 2 * mm, width=kop.logo_w, height=kop.logo_h, mask="auto"
        )
        x += kop.logo_w + GAP

    stamp = f"stand van {kop.stamp}"
    title_w = stringWidth(TITLE, FONT_BOLD, TITLE_SIZE)
    period_room = right - x - title_w - 2 * GAP
    period_size = next(
        (s for s in PERIOD_SIZES if stringWidth(kop.period, FONT_BOLD, s) <= period_room),
        PERIOD_SIZES[-1],
    )
    name_room = right - x - stringWidth(stamp, FONT, SMALL_SIZE) - 2 * GAP

    canvas.setFillColor(c.text_accent)
    canvas.setFont(FONT_BOLD, TITLE_SIZE)
    canvas.drawString(x, upper_y, TITLE)
    canvas.setFillColor(c.text)
    canvas.setFont(FONT_BOLD, period_size)
    canvas.drawRightString(
        right, upper_y, fit_text(kop.period, FONT_BOLD, period_size, period_room)
    )
    canvas.setFillColor(c.text_light)
    canvas.setFont(FONT, SMALL_SIZE)
    canvas.drawString(x, lower_y, fit_text(kop.bakery, FONT, SMALL_SIZE, name_room))
    canvas.drawRightString(right, lower_y, stamp)

    canvas.setStrokeColor(c.accent)
    canvas.setLineWidth(ACCENT_RULE)
    canvas.line(MARGIN, line_y, right, line_y)


def _draw_footer(
    canvas: Any, kop: Kop, c: PDFColors, page_w: float, page: int, total: int | None
) -> None:
    right = page_w - MARGIN
    line_y = MARGIN + FOOTER_BLOCK_HEIGHT - 1.5 * mm
    text_y = MARGIN + 1 * mm
    number = f"Blad {page} van {total}" if total else f"Blad {page}"
    room = right - MARGIN - stringWidth(number, FONT, FOOTER_SIZE) - 2 * GAP

    canvas.setStrokeColor(c.border_light)
    canvas.setLineWidth(0.5)
    canvas.line(MARGIN, line_y, right, line_y)
    canvas.setFillColor(c.text_light)
    canvas.setFont(FONT, FOOTER_SIZE)
    canvas.drawString(
        MARGIN, text_y, fit_text(f"{kop.bakery} · {TITLE} · {kop.period}", FONT, FOOTER_SIZE, room)
    )
    canvas.drawRightString(right, text_y, number)


def page_drawer(
    kop: Kop, c: PDFColors, pagesize: tuple[float, float], total: int | None
) -> Callable[[Any, Any], None]:
    """Paginafunctie voor het document: tekent kop en voet op elk blad.

    `total` is het aantal bladen; dat is pas bekend na een eerste opmaakronde.
    """
    page_w, page_h = pagesize

    def draw(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        _draw_header(canvas, kop, c, page_w, page_h)
        _draw_footer(canvas, kop, c, page_w, doc.page, total)
        canvas.restoreState()

    return draw
