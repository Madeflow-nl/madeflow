"""Kop en totalenstrook van het werkvel.

De kop is bewust smal: één regel met de titel en de periode links, de
bakkerij en de kerncijfers rechts, een klein logo ernaast en een accentlijn
eronder. Elke millimeter die de kop niet gebruikt, kan de bakker gebruiken.

De totalenstrook eronder beantwoordt de eerste vraag van de nacht: wat moet
er in totaal afgewogen worden. Per categorie het totaal en de ingrediënten
als lopende regel. De uitsplitsing per familie staat niet in de strook maar
in de Totaal-kolom van de familie zelf.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from html import unescape
from io import BytesIO
from typing import Any

from django.utils.formats import date_format
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import Image, Paragraph, Table, TableStyle

from branding.services_packbon import get_packbon_logo
from core.logging import get_logger
from core.models import Tenant
from orders.pdf._escape import para_text
from orders.pdf.fonts import FONT_SEMIBOLD
from orders.pdf.shared import PDFColors, build_panel
from production.dataclasses import DagkaartContext, DagkaartIngredientGroup
from production.pdfs.bereiding_v2_rows import CATEGORY_LABELS, spaced
from production.pdfs.bereiding_v2_werkvel_styles import MARGIN, PAGE_H, USABLE_W, Trede
from recipes.services.recipe_calc import format_weight

logger = get_logger(__name__)

LOGO_H = 9 * mm
LOGO_MAX_W = 0.22  # deel van de bruikbare breedte
LOGO_GAP = 4 * mm
ACCENT_RULE = 1.6
MIN_STRIP_COL_W = 26 * mm


def date_range_nl(date_from: date, date_to: date) -> str:
    """'29 augustus 2026' of '29 t/m 30 augustus 2026', OS-onafhankelijk.

    `date_format` en niet `strftime`: die laatste volgt de locale van de
    container en gaf op productie Engelse maandnamen.
    """
    if date_from == date_to:
        return date_format(date_from, "j F Y")
    same_month = date_from.month == date_to.month and date_from.year == date_to.year
    left = date_format(date_from, "j" if same_month else "j F")
    return f"{left} t/m {date_format(date_to, 'j F Y')}"


def _logo_flowable(tenant: Tenant | None) -> Image | None:
    """Klein logo op vaste hoogte, met behoud van de verhouding."""
    logo = get_packbon_logo(tenant)
    if not logo:
        return None
    try:
        from reportlab.lib.utils import ImageReader

        # Eén keer inlezen: het bestandsveld is na de eerste lezing dicht, en reportlab
        # leest voor de maat en voor de afbeelding elk apart.
        with logo.open("rb") as bestand:
            data = bestand.read()
        width, height = ImageReader(BytesIO(data)).getSize()
        if not width or not height:
            return None
        scale = LOGO_H / float(height)
        return Image(BytesIO(data), width=float(width) * scale, height=LOGO_H)
    except Exception:
        logger.warning("Logo voor het werkvel kon niet gelezen worden", exc_info=True)
        return None


def _pas_logo_in(logo: Image, max_w: float) -> float:
    """Verklein een te breed logo tot *max_w* (verhouding blijft); geeft de breedte terug."""
    if logo.drawWidth > max_w:
        logo.drawHeight = logo.drawHeight * max_w / logo.drawWidth
        logo.drawWidth = max_w
    return float(logo.drawWidth)


def build_header(
    dag_ctx: DagkaartContext,
    tenant: Tenant | None,
    c: PDFColors,
    s: dict[str, ParagraphStyle],
) -> Table:
    """Titel en periode links, bakkerij en kerncijfers rechts, logo ernaast."""
    summary = dag_ctx.summary
    title = Paragraph(
        f"{spaced('Werkvel')} · {spaced(date_range_nl(dag_ctx.date_from, dag_ctx.date_to))}",
        s["title"],
    )
    meta = Paragraph(
        f"{para_text(dag_ctx.bakery_name)}<br/>"
        f"{summary.product_count} producten · {summary.total_pieces} stuks · "
        f"{format_weight(summary.total_dough_kg * 1000)} deeg",
        s["meta"],
    )

    logo = _logo_flowable(tenant)
    if logo is None:
        cells: list[Any] = [title, meta]
        widths = [USABLE_W * 0.62, USABLE_W * 0.38]
    else:
        # De logokolom is zo breed als het logo (met een maximum): een breed woordmerk liep
        # uit een vaste kolom van 12% over de bakkerijnaam heen (filmopname 7 dec 2026).
        logo_w = _pas_logo_in(logo, USABLE_W * LOGO_MAX_W)
        cells = [title, meta, logo]
        widths = [USABLE_W * 0.55, USABLE_W * 0.45 - logo_w, logo_w]

    table = Table([cells], colWidths=widths)
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ALIGN", (-1, 0), (-1, 0), "RIGHT"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LINEBELOW", (0, 0), (-1, -1), ACCENT_RULE, c.accent),
                # Ruimte tussen de bakkerij en het logo.
                ("RIGHTPADDING", (1, 0), (1, 0), LOGO_GAP if logo is not None else 0),
            ]
        )
    )
    return table


def _group_text(group: DagkaartIngredientGroup) -> tuple[str, str]:
    """Kopregel met het categorietotaal, en de ingredienten als lopende regel."""
    label = CATEGORY_LABELS.get(group.category, group.category.title())
    total = sum((ingredient.total_g for ingredient in group.ingredients), Decimal("0"))
    head = f"{label} · {format_weight(total)}"
    line = " · ".join(
        f"{para_text(ingredient.name)} <b>{format_weight(ingredient.total_g)}</b>"
        for ingredient in group.ingredients
    )
    return head, line


def _head_width(head: str, style: ParagraphStyle) -> float:
    """Breedte van de gespatieerde kop ('B L O E M ...') in de labelstijl."""
    return float(stringWidth(" ".join(head.upper()), style.fontName, style.fontSize))


def _strip_widths(
    texts: list[tuple[str, str]],
    content_w: float,
    head_widths: list[float] | None = None,
) -> list[float]:
    """Verdeel de breedte naar tekstlengte, met een bodem per kolom.

    Naar aantal ingredienten verdelen ging mis: een categorie met twee lange
    namen kreeg dan een kolom waar de gespatieerde kop niet eens in past, en
    die brak verticaal uit elkaar. De bodem is daarom de gemeten breedte van
    de kop zelf (met MIN_STRIP_COL_W als ondergrens), zodat 'VLOEISTOF · 157,8 KG'
    op één regel blijft (klikproef 11 dec, punt 13).
    """
    # De kop staat gespatieerd, dus die telt ruwweg dubbel.
    weights = [float(max(2.2 * len(head), len(unescape(line)))) for head, line in texts]
    n = len(weights)
    heads = head_widths or [0.0] * n
    floors = [max(MIN_STRIP_COL_W, h) for h in heads]
    if sum(floors) > content_w:
        # Past niet: schaal de bodems naar rato, dan breekt elke kop even veel.
        floors = [f * content_w / sum(floors) for f in floors]

    # Kolommen onder hun bodem vastzetten, de rest naar tekstlengte verdelen,
    # tot er geen kolom meer onder zijn bodem zakt.
    fixed: dict[int, float] = {}
    while True:
        free = [i for i in range(n) if i not in fixed]
        room = content_w - sum(fixed.values())
        free_weight = sum(weights[i] for i in free)
        widths = {i: room * weights[i] / free_weight for i in free} if free_weight else {}
        under = [i for i in free if widths[i] < floors[i]]
        if not under:
            break
        for i in under:
            fixed[i] = floors[i]
    return [fixed.get(i, widths.get(i, 0.0)) for i in range(n)]


def build_totals_strip(
    dag_ctx: DagkaartContext, c: PDFColors, s: dict[str, ParagraphStyle]
) -> Table | None:
    """Gold-band strook met de totalen per categorie; None als er niets te wegen valt."""
    groups = [group for group in dag_ctx.ingredient_groups if group.ingredients]
    if not groups:
        return None

    band_w = 1 * mm
    texts = [_group_text(group) for group in groups]
    # build_panel zet 12pt padding links en rechts van elke cel.
    content_w = USABLE_W - band_w - 24 * len(groups)
    # De padding hoort bij de kolombreedte die ReportLab krijgt.
    head_widths = [_head_width(head, s["lbl"]) for head, _line in texts]
    col_widths = [band_w, *[w + 24 for w in _strip_widths(texts, content_w, head_widths)]]

    row: list[Any] = [
        "",
        *[[Paragraph(spaced(head), s["lbl"]), Paragraph(line, s["strip"])] for head, line in texts],
    ]
    return build_panel([row], col_widths, c, band_w=band_w)


def draw_continuation_header(
    dag_ctx: DagkaartContext, c: PDFColors, trede: Trede
) -> Callable[[Any, Any], None]:
    """Regeltje bovenaan vel 2 en verder: waar dit vel bij hoort.

    De volle kop staat alleen op het eerste vel; daaronder moet de ruimte naar
    de recepten. Maar een los vel zonder datum naast de mengkuip is een vel dat
    je niet durft te vertrouwen, dus krijgt elk volgend vel een smalle regel in
    de bovenmarge met de periode, de bakkerij en het volgnummer.
    """

    def draw(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont(FONT_SEMIBOLD, trede.body)
        canvas.setFillColor(c.text_accent)
        canvas.drawString(
            MARGIN,
            PAGE_H - MARGIN + trede.body * 0.7,
            f"WERKVEL · {date_range_nl(dag_ctx.date_from, dag_ctx.date_to)}"
            f" · {dag_ctx.bakery_name} · vel {doc.page}",
        )
        canvas.restoreState()

    return draw
