"""Plaats blokken van bekende afmeting op zo weinig mogelijk vellen.

De packer kent alleen getallen. Hij meet niets zelf: breedte en hoogte komen
van de aanroeper, die ze bij ReportLab heeft opgevraagd. De payload wordt
doorgegeven zoals hij binnenkwam, nooit aangeraakt of gewijzigd.

Model: een vel bestaat uit stroken naast elkaar, een strook uit rijen onder
elkaar, en een rij uit blokken naast elkaar. Een strook is zo breed als het
eerste (breedste) blok erin; smalle blokken kunnen daardoor een rij delen
binnen die breedte. Dat is precies wat een werkvel nodig heeft: een brede
receptfamilie als kolom, met twee losse recepten naast elkaar eronder.

Het algoritme is first-fit decreasing: sorteer aflopend op breedte, dan op
hoogte, en leg elk blok op de eerste plek waar het past, ook op een eerder
vel. Niet optimaal, wel voorspelbaar en stabiel, en dat is hier belangrijker:
dezelfde bestelling geeft hetzelfde vel.

Blokken die niet passen zijn nooit een stille fout. Te breed voor het vel is
een ValueError; hoger dan het vel krijgt een eigen vel, gemarkeerd met
`oversized`, zodat de aanroeper daar een splitsbare tabel kan neerzetten.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from reportlab.platypus import Table, TableStyle


@dataclass(frozen=True)
class Item:
    """Eén blok: de afmetingen die de aanroeper heeft gemeten, plus zijn payload."""

    width: float
    height: float
    payload: Any


@dataclass
class Row:
    """Blokken naast elkaar binnen een strook."""

    items: list[Item]
    width: float
    height: float


@dataclass
class Strip:
    """Rijen onder elkaar; zo breed als het eerste blok dat erin kwam."""

    width: float
    rows: list[Row] = field(default_factory=list)
    oversized: bool = False


Page = list[Strip]


def strip_height(strip: Strip, gap: float) -> float:
    """Hoogte van een strook inclusief de tussenruimte tussen de rijen."""
    if not strip.rows:
        return 0.0
    return sum(row.height for row in strip.rows) + gap * (len(strip.rows) - 1)


def pack(items: list[Item], usable_w: float, avail_h: float, gap: float) -> list[Page]:
    """Verdeel `items` over vellen van `usable_w` bij `avail_h`, met `gap` ertussen.

    Waarheids-contract: de payloads komen er ongewijzigd weer uit, elk blok
    komt precies één keer terug, en geen enkele strook wordt breder dan het
    blok waarmee hij begon. Een blok dat breder is dan het vel is een fout,
    geen afgeknipte rand.
    """
    if gap < 0:
        raise ValueError(f"gap moet 0 of groter zijn, kreeg {gap}")
    if avail_h <= 0:
        raise ValueError(f"avail_h moet groter dan 0 zijn, kreeg {avail_h}")
    for item in items:
        if item.width > usable_w:
            raise ValueError(
                f"blok van {item.width:.1f} past niet op een vel van {usable_w:.1f} breed"
            )

    pages: list[Page] = []
    for item in sorted(items, key=lambda i: (-i.width, -i.height)):
        if item.height > avail_h:
            pages.append([_new_strip(item, oversized=True)])
            continue
        if not _place_on_existing_page(pages, item, usable_w, avail_h, gap):
            pages.append([_new_strip(item)])
    return pages


def _new_strip(item: Item, *, oversized: bool = False) -> Strip:
    row = Row(items=[item], width=item.width, height=item.height)
    return Strip(width=item.width, rows=[row], oversized=oversized)


def _place_on_existing_page(
    pages: list[Page], item: Item, usable_w: float, avail_h: float, gap: float
) -> bool:
    """Eerste vel waar het blok past wint; een vel met een reus slaan we over."""
    for page in pages:
        if any(strip.oversized for strip in page):
            continue
        for strip in page:
            if item.width <= strip.width and _try_place_in_strip(strip, item, avail_h, gap):
                return True
        used = sum(strip.width for strip in page) + gap * (len(page) - 1)
        if used + gap + item.width <= usable_w:
            page.append(_new_strip(item))
            return True
    return False


def _try_place_in_strip(strip: Strip, item: Item, avail_h: float, gap: float) -> bool:
    """Naast een blok in een bestaande rij, anders als nieuwe rij eronder."""
    for row in strip.rows:
        if row.width + gap + item.width > strip.width:
            continue
        growth = max(0.0, item.height - row.height)
        if strip_height(strip, gap) + growth <= avail_h:
            row.items.append(item)
            row.width += gap + item.width
            row.height += growth
            return True

    if strip_height(strip, gap) + gap + item.height <= avail_h:
        strip.rows.append(Row(items=[item], width=item.width, height=item.height))
        return True
    return False


# ── Omzetting naar ReportLab ─────────────────────────────────

_FLUSH: list[tuple[Any, ...]] = [
    ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ("LEFTPADDING", (0, 0), (-1, -1), 0),
    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
    ("TOPPADDING", (0, 0), (-1, -1), 0),
    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
]


def to_flowables(pages: list[Page], gap: float) -> list[Any]:
    """Eén flowable per vel: geneste tabellen, tussenruimte via padding.

    Een vel met een reus levert de payload onverpakt op. Een tabel in een
    tabel kan bij ReportLab niet over pagina's splitsen, en juist daar moet
    dat kunnen.
    """
    flowables: list[Any] = []
    for page in pages:
        if len(page) == 1 and page[0].oversized:
            flowables.append(page[0].rows[0].items[0].payload)
        else:
            flowables.append(_page_table(page, gap))
    return flowables


def _page_table(page: Page, gap: float) -> Table:
    cells = [_strip_table(strip, gap) for strip in page]
    table = Table([cells], colWidths=_widths([strip.width for strip in page], gap))
    table.setStyle(TableStyle([*_FLUSH, *_right_gaps(len(page), gap)]))
    # Zonder dit centreert ReportLab een tabel die smaller is dan het frame,
    # en dan zweeft een half gevuld vel in het midden van het papier.
    table.hAlign = "LEFT"
    return table


def _strip_table(strip: Strip, gap: float) -> Table:
    cells = [[_row_table(row, gap)] for row in strip.rows]
    table = Table(cells, colWidths=[strip.width])
    bottom_gaps = [("BOTTOMPADDING", (0, r), (0, r), gap) for r in range(len(strip.rows) - 1)]
    table.setStyle(TableStyle([*_FLUSH, *bottom_gaps]))
    table.hAlign = "LEFT"
    return table


def _row_table(row: Row, gap: float) -> Table:
    cells = [item.payload for item in row.items]
    table = Table([cells], colWidths=_widths([item.width for item in row.items], gap))
    table.setStyle(TableStyle([*_FLUSH, *_right_gaps(len(row.items), gap)]))
    table.hAlign = "LEFT"
    return table


def _widths(widths: list[float], gap: float) -> list[float]:
    """De tussenruimte hoort bij de kolom ervoor, zodat de inhoud zijn breedte houdt."""
    return [w + (gap if i < len(widths) - 1 else 0) for i, w in enumerate(widths)]


def _right_gaps(n_cols: int, gap: float) -> list[tuple[Any, ...]]:
    return [("RIGHTPADDING", (c, 0), (c, -1), gap) for c in range(n_cols - 1)]
