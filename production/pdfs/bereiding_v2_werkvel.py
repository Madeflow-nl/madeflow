"""Tabellen van het werkvel: één receptfamilie of één los recept per blok.

De cijfers en de groepering komen ongewijzigd uit de bestaande rij-builder van
de proceskaart. Wat hier gebeurt is puur tekenwerk: kolombreedtes die met de
letterladder meeschalen, K5-kleuren uit de tenant-branding, en een kolomkop
die naast aantal en eindgewicht ook het portiegewicht toont, zodat de bakker
niet meer hoeft te rekenen wat er per stuk de kuip in gaat.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO

from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from core.models import Tenant
from orders.pdf._escape import para_text
from orders.pdf.fonts import FONT, FONT_BOLD, FONT_SEMIBOLD
from orders.pdf.shared import PDFColors, load_colors
from production.dataclasses import DagkaartContext, FamilyProduct, ProductFamily
from production.pdfs.bereiding_v2_rows import (
    build_family_rows,
    compact_weight,
    fmt_weight,
    spaced,
)
from production.pdfs.bereiding_v2_werkvel_header import (
    build_header,
    build_totals_strip,
    draw_continuation_header,
)
from production.pdfs.bereiding_v2_werkvel_styles import (
    GAP,
    MARGIN,
    PAGE_H,
    PAGE_W,
    USABLE_H,
    USABLE_W,
    Trede,
    build_styles,
    ladder,
)
from production.pdfs.werkvel_packer import Item, Page, pack, to_flowables

# De eerste twee rijen (kolomkop + productregel) herhalen als een tabel over
# meerdere vellen moet splitsen.
REPEAT_ROWS = 2


def product_caption(product: FamilyProduct) -> str:
    """Kolomkop per product: '21 × 400g gebakken · afwegen 462g'.

    Het portiegewicht is het deeggewicht per stuk. `max(quantity, 1)` houdt een
    familie met aantal 0 heel: die staat er dan met portie gelijk aan het
    totaal, in plaats van de hele PDF om te gooien.
    """
    portion = product.portion_weight_g
    if portion is None:
        portion = product.dough_weight_g // max(product.quantity, 1)
    caption = (
        f"{product.quantity} × {compact_weight(product.weight_g)} gebakken"
        f" · afwegen {compact_weight(portion)}"
    )
    if product.batch_count is not None and product.batch_count > 0:
        label = "batch" if product.batch_count == 1 else "batches"
        caption += f" · {product.batch_count} {label}"
    if product.versie is not None:
        # Herleidbaarheid (B12): met welke receptversie deze kaart gerekend is.
        caption += f" · v{product.versie}"
    return caption


def _rows_with_portion(
    family: ProductFamily, s: dict[str, ParagraphStyle]
) -> tuple[list[list[object]], list[str]]:
    """De rijen van de proceskaart, met het portiegewicht in de productregel."""
    rows, row_types = build_family_rows(family, s)
    if len(rows) > 1:
        rows[1] = [
            "",
            "",
            *[Paragraph(product_caption(p), s["pq"]) for p in family.products],
        ]
    return rows, row_types


def _base_style(c: PDFColors, trede: Trede) -> list[tuple[object, ...]]:
    """Grondstijl die beide tabellen delen.

    LEADING hoort er expliciet bij: ReportLab houdt die anders op 12pt, ook
    als de letter op 5,5pt staat, en dan zijn de rijen twee keer zo hoog als
    nodig.
    """
    return [
        ("FONTNAME", (0, 0), (-1, -1), FONT),
        ("FONTSIZE", (0, 0), (-1, -1), trede.body),
        ("LEADING", (0, 0), (-1, -1), trede.body + 2),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), trede.body * 0.6),
        ("RIGHTPADDING", (0, 0), (-1, -1), trede.body * 0.6),
        ("TOPPADDING", (0, 0), (-1, -1), trede.pad),
        ("BOTTOMPADDING", (0, 0), (-1, -1), trede.pad),
        ("TEXTCOLOR", (0, 0), (-1, -1), colors.black),
        ("BOX", (0, 0), (-1, -1), 0.6, c.border),
    ]


def _row_style(
    row_types: list[str], c: PDFColors, trede: Trede, last_col: int
) -> list[tuple[object, ...]]:
    """Per rijtype de opmaak: sectiekop, subtotaal, zebra."""
    cmds: list[tuple[object, ...]] = []
    for r, rtype in enumerate(row_types):
        if rtype == "section":
            cmds += [
                ("BACKGROUND", (0, r), (last_col, r), c.background_dark),
                ("SPAN", (0, r), (last_col, r)),
                ("LINEABOVE", (0, r), (last_col, r), 0.4, c.border_light),
            ]
        elif rtype == "sub":
            cmds += [
                ("FONTNAME", (1, r), (last_col, r), FONT_BOLD),
                ("FONTSIZE", (1, r), (last_col, r), trede.body * 1.25),
                ("LEADING", (0, r), (last_col, r), trede.body * 1.35 + 2),
                ("TEXTCOLOR", (1, r), (last_col, r), c.text_accent),
                ("LINEABOVE", (0, r), (last_col, r), 0.5, c.border),
            ]
        elif rtype == "ing" and r % 2 == 1:
            cmds.append(("BACKGROUND", (0, r), (last_col, r), c.background))
    return cmds


def family_table(
    family: ProductFamily, c: PDFColors, s: dict[str, ParagraphStyle], trede: Trede
) -> tuple[Table, float]:
    """Tabel voor een familie met meerdere producten, plus zijn breedte."""
    n = len(family.products)
    col_widths = [trede.label_w, trede.total_w, *([trede.product_w] * n)]
    rows, row_types = _rows_with_portion(family, s)
    if not rows:
        rows, row_types = [[""]], ["ing"]
        col_widths = [trede.label_w]

    table = Table(rows, colWidths=col_widths, repeatRows=REPEAT_ROWS)
    last_col = len(col_widths) - 1
    cmds = _base_style(c, trede)
    cmds += [
        ("BACKGROUND", (0, 0), (last_col, 1), c.background_dark),
        ("ALIGN", (1, 0), (last_col, -1), "RIGHT"),
        ("ALIGN", (2, 0), (last_col, 1), "CENTER"),
        ("FONTNAME", (1, 2), (1, -1), FONT_SEMIBOLD),
        ("FONTSIZE", (1, 2), (1, -1), trede.body * 1.15),
        ("TEXTCOLOR", (1, 2), (1, -1), c.text_accent),
        ("LINEAFTER", (1, 0), (1, -1), 0.4, c.border_light),
    ]
    cmds += _row_style(row_types, c, trede, last_col)
    table.setStyle(TableStyle(cmds))
    return table, sum(col_widths)


def loose_table(
    family: ProductFamily, c: PDFColors, s: dict[str, ParagraphStyle], trede: Trede
) -> tuple[Table, float]:
    """Tabel voor een los recept: naam en portie boven, daaronder twee kolommen."""
    product = family.products[0] if family.products else None
    rows: list[list[object]] = [
        [
            [
                Paragraph(
                    para_text(product.product_name if product else family.label), s["loose_t"]
                ),
                Paragraph(product_caption(product) if product else "", s["loose_q"]),
            ],
            "",
        ],
        [Paragraph(spaced("Ingrediënt"), s["col_l"]), Paragraph(spaced("Totaal"), s["col_r"])],
    ]
    row_types: list[str] = ["title", "header"]

    for section in family.sections:
        voorbereiding = [r for r in section.child_refs if r.role != "afwerking"]
        afwerking = [r for r in section.child_refs if r.role == "afwerking"]
        label = f"{section.label}  ·  {section.prep_notes}" if section.prep_notes else section.label
        rows.append([Paragraph(spaced(label), s["sec"]), ""])
        row_types.append("section")
        for ref in voorbereiding:
            rows.append([Paragraph(f"↑ {para_text(ref.label)}", s["ref"]), fmt_weight(ref.total)])
            row_types.append("ref")
        for ingredient in section.ingredients:
            rows.append(
                [Paragraph(para_text(ingredient.name), s["ing"]), fmt_weight(ingredient.total)]
            )
            row_types.append("ing")
        subtotal = section.subtotal_per_product[0] if section.subtotal_per_product else None
        rows.append([Paragraph(spaced("Subtotaal"), s["sub_loose"]), fmt_weight(subtotal)])
        row_types.append("sub")
        for ref in afwerking:
            rows.append([Paragraph(f"↓ {para_text(ref.label)}", s["ref"]), fmt_weight(ref.total)])
            row_types.append("ref_down")

    width = trede.loose_w
    table = Table(rows, colWidths=[width * 0.64, width * 0.36], repeatRows=REPEAT_ROWS)
    cmds = _base_style(c, trede)
    cmds += [
        ("SPAN", (0, 0), (1, 0)),
        ("ALIGN", (1, 1), (1, -1), "RIGHT"),
        ("BACKGROUND", (0, 1), (1, 1), c.background_dark),
        ("LINEBELOW", (0, 0), (1, 0), 0.4, c.border_light),
        ("FONTNAME", (1, 2), (1, -1), FONT_SEMIBOLD),
        ("TEXTCOLOR", (1, 2), (1, -1), c.text_accent),
    ]
    cmds += _row_style(row_types, c, trede, last_col=1)
    for r, rtype in enumerate(row_types):
        if rtype == "sub":
            cmds.append(("FONTSIZE", (1, r), (1, r), trede.body * 1.1))
    table.setStyle(TableStyle(cmds))
    return table, width


# ── Samenstelling ────────────────────────────────────────────


@dataclass(frozen=True)
class WerkvelResult:
    """De PDF plus wat de ladder ervan gemaakt heeft, zodat tests dat kunnen zien."""

    pdf: bytes
    trede: Trede
    pages: int


def _blocks(
    families: list[ProductFamily], c: PDFColors, s: dict[str, ParagraphStyle], trede: Trede
) -> list[tuple[Table, float]]:
    """Eén blok per familie: breed met een kolom per product, of smal als los recept."""
    blocks: list[tuple[Table, float]] = []
    for family in families:
        if len(family.products) >= 2:
            blocks.append(family_table(family, c, s, trede))
        else:
            blocks.append(loose_table(family, c, s, trede))
    return blocks


def _measured_head(
    dag_ctx: DagkaartContext,
    tenant: Tenant,
    c: PDFColors,
    s: dict[str, ParagraphStyle],
) -> tuple[list[object], float]:
    """Kop en totalenstrook, plus de hoogte die ze samen opeten.

    De flowables die hier gemeten worden gaan straks zelf naar `doc.build`.
    Twee keer bouwen zou betekenen dat de meting over andere objecten gaat
    dan de render, en dan valt er stil een tweede vel.
    """
    head: list[object] = []
    height = 0.0
    versiewissels = (
        Paragraph("<br/>".join(para_text(z) for z in dag_ctx.versiewissels), s["meta"])
        if dag_ctx.versiewissels
        else None
    )
    for flowable in (
        build_header(dag_ctx, tenant, c, s),
        versiewissels,
        build_totals_strip(dag_ctx, c, s),
    ):
        if flowable is None:
            continue
        height += flowable.wrap(USABLE_W, USABLE_H)[1]
        head.append(flowable)
        head.append(Spacer(1, GAP))
        height += GAP
    return head, height


def _pack_at(blocks: list[tuple[Table, float]], avail_h: float) -> list[Page] | None:
    """Meet elk blok en laat de packer het verdelen; None als er geen ruimte is."""
    if avail_h <= 0:
        return None
    items = [
        Item(width=width, height=table.wrap(width, avail_h)[1], payload=table)
        for table, width in blocks
    ]
    return pack(items, USABLE_W, avail_h, GAP)


def _fits_on_one_sheet(pages: list[Page]) -> bool:
    """Klaar met zoeken, of is er nog winst te halen op een krappere trede?

    Een blok dat hoger is dan het vel krijgt van de packer een eigen pagina.
    Dat telt niet als passen: het blok splitst straks alsnog over twee vellen,
    terwijl een kleinere letter het misschien wel in een keer trekt.
    """
    if len(pages) > 1:
        return False
    return not any(strip.oversized for page in pages for strip in page)


def generate_werkvel_pdf(
    dag_ctx: DagkaartContext,
    families: list[ProductFamily],
    tenant: Tenant,
) -> WerkvelResult:
    """Bouw het werkvel: zo groot mogelijk gezet, op zo weinig mogelijk vellen.

    De ladder loopt van ruim naar krap en stopt bij de eerste trede die alles
    op één vel krijgt. Lukt dat nergens, dan wint de krapste trede: die geeft
    het minste papier.

    Een familie die op deze trede te breed is voor het vel is geen reden om te
    stoppen: een krappere trede heeft smallere kolommen en trekt het vaak wel.
    Pas als de hele ladder op is blijft er niets over dan de fout doorgeven,
    want stil afknippen zou de bakker een half recept geven.
    """
    c = load_colors(tenant=tenant)
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=(PAGE_W, PAGE_H),
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN,
        title="Werkvel",
    )

    chosen: tuple[Trede, list[object], list[Page]] | None = None
    too_wide: ValueError | None = None
    for trede in ladder():
        s = build_styles(c, trede)
        head, head_h = _measured_head(dag_ctx, tenant, c, s)
        try:
            pages = _pack_at(_blocks(families, c, s, trede), USABLE_H - head_h)
        except ValueError as exc:
            too_wide = exc
            continue
        if pages is None:
            continue
        chosen = (trede, head, pages)
        if _fits_on_one_sheet(pages):
            break

    if chosen is None and too_wide is not None:
        raise too_wide
    if chosen is None:
        trede = ladder()[-1]
        head, _ = _measured_head(dag_ctx, tenant, c, build_styles(c, trede))
        chosen = (trede, head, [])

    trede, head, pages = chosen
    story: list[object] = [*head]
    for index, flowable in enumerate(to_flowables(pages, GAP)):
        if index:
            story.append(PageBreak())
        story.append(flowable)

    doc.build(story, onLaterPages=draw_continuation_header(dag_ctx, c, trede))
    pdf = buf.getvalue()
    return WerkvelResult(pdf=pdf, trede=trede, pages=len(PdfReader(BytesIO(pdf)).pages))
