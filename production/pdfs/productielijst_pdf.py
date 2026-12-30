"""Productielijst: per dag Besteld, Los, een kolom per eigen verkooppunt en Totaal.

Gemaakt voor de praktijk van één of twee bakdagen: elke dag is een blok van
drie kolommen onder de dagnaam. Tot en met drie dagen staat alles op één
staand vel; een langere periode gaat liggend, tot en met een week op één vel.
De letter krimpt net zo ver als nodig is om de producten op één vel te houden,
maar niet onder 8 punten: zijn er dan nog te veel regels, dan loopt de tabel
door op een tweede vel met dezelfde kop.

De dag van vandaag valt op (kleur, het woord "vandaag" en een lijn eromheen,
zodat het ook zwart-wit te zien is) en elke productregel heeft een afvinkvakje.
Kop en voet staan op elk blad en worden getekend door `productielijst_pdf_kop`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from io import BytesIO
from typing import Any

from django.utils import timezone
from django.utils.formats import date_format
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (
    Flowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Table,
    TableStyle,
)

from core.models import Tenant
from orders.pdf.fonts import FONT, FONT_BOLD
from orders.pdf.shared import PDFColors, load_colors
from production.dataclasses import DayQuantities, ProductData, ProductionContext, TotalData
from production.pdfs.productielijst_pdf_kop import (
    FOOTER_BLOCK_HEIGHT,
    HEADER_BLOCK_HEIGHT,
    MARGIN,
    Kop,
    build_kop,
    fit_text,
    page_drawer,
)

# Tot en met drie dagblokken past naast de productnaam op een staand vel.
MAX_DAYS_PORTRAIT = 3
# Liggend past een week naast elkaar (getalkolom van bijna 10 mm); een langere
# periode volgt op een nieuw vel.
MAX_DAYS_LANDSCAPE = 7
# Eerst de naam, daarna de getallen. Na Totaal heeft elke dag een smalle kolom met
# het afvinkvakje van de pakbon, met een dun lijntje ertussen.
CHECK_SIZE_MAX = 11.0
CHECK_RADIUS = 3.0
CHECK_EDGE = 5.0  # lucht links en rechts van het vakje
CHECK_COL = CHECK_SIZE_MAX + 2 * CHECK_EDGE
NAME_COL = 0
FIRST_NUMBER_COL = 1
PRODUCT_COL_MIN = 62 * mm
NUMBER_COL_MAX = 18 * mm
# "Los" is de winkelvoorraad (losse verkoop); zo noemt de bakker hem op papier.
COLUMN_LABELS = ("Besteld", "Los", "Totaal")
COLS_PER_DAY = len(COLUMN_LABELS)
# Past "Besteld" niet (een week liggend zonder eigen punten), dan blijft de week op een
# vel met de kop "Best." en een smallere vakjeskolom (productowner 19 dec 2026, "5b").
COLUMN_LABELS_SMAL = ("Best.", "Los", "Totaal")
CHECK_EDGE_SMAL = 2.5
CHECK_COL_SMAL = CHECK_SIZE_MAX + 2 * CHECK_EDGE_SMAL
# Een puntnaam als kolomkop mag op twee regels; de kopregel wordt dan één regel hoger.
PUNT_LABEL_LINES = 2
HEADER_ROWS = 2
NAME_CELL_PADDING = 10  # celmarge links en rechts van de naam, in punten
NUMBER_CELL_PADDING = 2  # idem voor een getalkolom
# Het breedste getal dat in een getalkolom moet passen.
WIDEST_NUMBER = "888"
# Tot deze lettergrootte krimpt het vel om een lange productnaam heel te houden.
NAME_FIT_FLOOR = 10.0
# De kolomkoppen onder de dagnaam blijven klein, zodat de kolom smal kan.
LABEL_FONT_MAX = 9.0
LABEL_FONT_MIN = 6.0
LABEL_AIR = 2.0
TODAY_LABEL = "vandaag"
# Past "vandaag" op deze lettergrootte niet achter de dagnaam, dan blijft het woord weg.
TODAY_FONT_MIN = 8.0
TODAY_BOX = 1.5
LONG_DAY_FORMAT = "l j F"
SHORT_DAY_FORMAT = "D j b"
# "woensdag 25 november" moet boven drie smalle kolommen passen.
DAY_FONT_MAX = 11.0
# Het kader van het document houdt rondom deze marge aan, in punten.
FRAME_PADDING = 6


@dataclass(frozen=True)
class _Koppen:
    """De drie kolomkoppen van een dag en de breedte van de vakjeskolom."""

    labels: tuple[str, str, str]
    check_col: float


VOLUIT = _Koppen(COLUMN_LABELS, CHECK_COL)
SMAL = _Koppen(COLUMN_LABELS_SMAL, CHECK_COL_SMAL)


@dataclass(frozen=True)
class _Step:
    """Eén trede van de letterladder: lettergrootte en celmarge in punten."""

    font_size: float
    padding: float

    @property
    def leading(self) -> float:
        return self.font_size * 1.2

    @property
    def row_height(self) -> float:
        return self.leading + 2 * self.padding


# Van ruim naar krap; de eerste trede waarbij alles op één vel past wint.
_LADDER = (
    _Step(14, 6),
    _Step(13, 5),
    _Step(12, 4),
    _Step(11, 3),
    _Step(10, 2.5),
    _Step(9, 2),
    _Step(8, 1.5),
)


def _period_label(days: list[date]) -> str:
    """Datumregel onder de titel, in het Nederlands (date_format, niet strftime)."""
    if len(days) == 1:
        return date_format(days[0], "l j F Y")
    return f"{date_format(days[0], 'l j F')} t/m {date_format(days[-1], 'l j F Y')}"


def _visible_categories(ctx: ProductionContext) -> list[tuple[str, list[ProductData]]]:
    """Categorieën met alleen de producten die in de periode gebakken worden."""
    result = []
    for cat in ctx.categories:
        products = [p for p in cat.products if p.grand_total.total > 0]
        if products:
            result.append((cat.name, products))
    return result


def _num(value: int) -> str:
    return str(value) if value else ""


def _punten(ctx: ProductionContext) -> tuple[str, ...]:
    """Eigen verkooppunten met een interne bestelling in de periode, op naam.

    Alleen punten die echt iets krijgen: een lege kolom is op papier ruis.
    """
    namen = {
        punt.naam
        for cat in ctx.categories
        for product in cat.products
        for dq in product.per_day.values()
        for punt in dq.intern_per_punt
    }
    return tuple(sorted(namen))


def _cols(punten: tuple[str, ...]) -> int:
    """Kolommen per dag: Besteld, Los, een per punt, Totaal."""
    return COLS_PER_DAY + len(punten)


def _punt_aantal(dq: DayQuantities, naam: str) -> int:
    return sum(p.aantal for p in dq.intern_per_punt if p.naam == naam)


def _koppen_passen(
    page_width: float, day_count: int, punten: tuple[str, ...], koppen: _Koppen = VOLUIT
) -> bool:
    """Past elk woord van de kolomkoppen op de kleinste kopletter in een getalkolom?"""
    _product_w, number_w = _column_widths(
        day_count, page_width, _cols(punten), check_col=koppen.check_col
    )
    words = [*koppen.labels, *(word for naam in punten for word in naam.split())]
    widest = max(stringWidth(word, FONT_BOLD, LABEL_FONT_MIN) for word in words)
    return bool(widest <= number_w - NUMBER_CELL_PADDING - LABEL_AIR)


def _indeling(days: list[date], punten: tuple[str, ...]) -> tuple[bool, int, _Koppen]:
    """Staand of liggend, hoeveel dagen per tabel, en welke koppen.

    Zonder punten de vaste indeling: tot drie dagen staand, anders liggend met een
    week per tabel; past "Besteld" dan niet, dan de smalle koppen. Met punten zijn er
    per dag meer kolommen: dan liggend zodra de koppen staand niet passen, en desnoods
    minder dagen per tabel (een vel per stuk).
    """
    portrait = len(days) <= MAX_DAYS_PORTRAIT
    if not punten:
        per_table = MAX_DAYS_PORTRAIT if portrait else MAX_DAYS_LANDSCAPE
        width = A4[0] if portrait else landscape(A4)[0]
        dagen = min(len(days), per_table)
        koppen = VOLUIT if _koppen_passen(width, dagen, punten) else SMAL
        return portrait, per_table, koppen
    if portrait and _koppen_passen(A4[0], len(days), punten):
        return True, MAX_DAYS_PORTRAIT, VOLUIT
    per_table = min(len(days), MAX_DAYS_LANDSCAPE)
    while per_table > 1 and not _koppen_passen(landscape(A4)[0], per_table, punten):
        per_table -= 1
    return False, per_table, VOLUIT


class _Vakje(Flowable):  # type: ignore[misc]
    """Afvinkvakje zoals op de pakbon: afgerond, lijn van 1 punt, in de tekstkleur."""

    def __init__(self, size: float, color: Any) -> None:
        super().__init__()
        self.width = self.height = size
        self._color = color

    def wrap(self, _avail_width: float, _avail_height: float) -> tuple[float, float]:
        return self.width, self.height

    def draw(self) -> None:
        self.canv.setStrokeColor(self._color)
        self.canv.setLineWidth(1)
        self.canv.roundRect(0, 0, self.width, self.height, CHECK_RADIUS, stroke=1, fill=0)


def _today_index(days: list[date]) -> int | None:
    """Plaats van vandaag in de reeks dagen (lokale datum van de bakkerij), of None."""
    today = timezone.localdate()
    return days.index(today) if today in days else None


def _column_widths(
    day_count: int, page_width: float, cols: int = COLS_PER_DAY, *, check_col: float = CHECK_COL
) -> tuple[float, float]:
    """Breedte van de productkolom en van één getalkolom (naast de vakjeskolommen)."""
    number_cols = day_count * cols
    usable = page_width - 2 * MARGIN - day_count * check_col
    number_w = min(NUMBER_COL_MAX, (usable - PRODUCT_COL_MIN) / number_cols)
    return usable - number_cols * number_w, number_w


def _name_lines(name: str, size: float, width: float) -> list[str]:
    """De naam op één regel, of op twee als hij niet past; pas daarna inkorten."""
    if stringWidth(name, FONT, size) <= width:
        return [name]
    words = name.split()
    first = ""
    while words and stringWidth(f"{first} {words[0]}".strip(), FONT, size) <= width:
        first = f"{first} {words.pop(0)}".strip()
    if not first:
        return [fit_text(name, FONT, size, width)]
    return [first, fit_text(" ".join(words), FONT, size, width)]


def _pick_step(
    names: list[str], fixed_rows: int, product_w: float, number_w: float, page_height: float
) -> _Step:
    """Grootste trede waarbij alle rijen op één vel passen en de namen heel blijven.

    `fixed_rows` zijn de categoriekopjes en de totaalrij. De letter krimpt tot
    NAME_FIT_FLOOR om namen op één regel te houden; een naam die dan nog te lang is
    breekt op twee regels en houdt de letter niet klein voor de rest.
    Past het op de kleinste trede (8 punten) nog niet, dan wint die toch: de tabel
    loopt dan door op een volgend vel, de letter wordt niet kleiner.
    """
    available = (
        page_height - 2 * MARGIN - HEADER_BLOCK_HEIGHT - FOOTER_BLOCK_HEIGHT - 2 * FRAME_PADDING
    )
    name_width = product_w - NAME_CELL_PADDING
    number_room = number_w - NUMBER_CELL_PADDING

    def fits(step: _Step) -> bool:
        if stringWidth(WIDEST_NUMBER, FONT_BOLD, step.font_size) > number_room:
            return False
        lines = sum(len(_name_lines(name, step.font_size, name_width)) for name in names)
        rows = HEADER_ROWS + fixed_rows + len(names)
        height = rows * step.row_height + (lines - len(names)) * step.leading
        return bool(height <= available)

    fitting = [s for s in _LADDER if fits(s)]
    if not fitting:
        return _LADDER[-1]
    roomy = [s for s in fitting if s.font_size >= NAME_FIT_FLOOR]
    if not roomy:
        return fitting[0]

    def cost(step: _Step) -> tuple[int, int]:
        """Aantal ingekorte en aantal gebroken namen op deze trede."""
        lines = [_name_lines(name, step.font_size, name_width) for name in names]
        cut = sum(" ".join(parts) != name for parts, name in zip(lines, names, strict=True))
        return cut, sum(len(parts) > 1 for parts in lines)

    # De grootste trede met de minste gebroken namen; min() houdt bij gelijk de eerste.
    best = min(roomy, key=cost)
    # Wordt er hoe dan ook een naam ingekort, dan de kleinste ruime trede: die toont het meest.
    return roomy[-1] if cost(best)[0] else best


def _day_title(
    day: date, day_format: str, *, is_today: bool, room: float, size: float
) -> tuple[str, float]:
    """Dagnaam voor de kop met zijn lettergrootte.

    Vandaag krijgt er het woord "vandaag" achter: eerst voluit, anders met de korte
    dagnaam, anders kleiner tot TODAY_FONT_MIN. Past het dan nog niet, dan blijft het
    woord weg; de kleur en de lijn markeren de dag dan nog steeds.
    """
    title = date_format(day, day_format)
    if not is_today:
        return title, size
    marked = f"{title} · {TODAY_LABEL}"
    if stringWidth(marked, FONT_BOLD, size) <= room:
        return marked, size
    marked = f"{date_format(day, SHORT_DAY_FORMAT)} · {TODAY_LABEL}"
    fitted = size
    while fitted > TODAY_FONT_MIN and stringWidth(marked, FONT_BOLD, fitted) > room:
        fitted = max(fitted - 1, TODAY_FONT_MIN)
    if stringWidth(marked, FONT_BOLD, fitted) <= room:
        return marked, fitted
    return title, size


def _labels(punt_labels: tuple[str, ...] = (), koppen: _Koppen = VOLUIT) -> tuple[str, ...]:
    """Kolomkoppen van één dag: de punten tussen Los en Totaal."""
    besteld, los, totaal = koppen.labels
    return (besteld, los, *punt_labels, totaal)


def _punt_label(naam: str, size: float, room: float) -> str:
    """Puntnaam als kolomkop: op één of twee regels, pas daarna ingekort."""
    return "\n".join(_name_lines(naam, size, room)[:PUNT_LABEL_LINES])


def _header_rows(
    titles: list[str], punt_labels: tuple[str, ...] = (), koppen: _Koppen = VOLUIT
) -> list[list[Any]]:
    """Twee kopregels: de dagnaam boven zijn kolommen."""
    labels_per_day = _labels(punt_labels, koppen)
    top: list[Any] = ["Product"]
    labels: list[Any] = [""]
    for title in titles:
        top += [title] + [""] * len(labels_per_day)
        labels += (*labels_per_day, "")  # de vakjeskolom valt onder Totaal
    return [top, labels]


def _product_cells(
    product: ProductData, days: list[date], punten: tuple[str, ...] = ()
) -> list[str]:
    """Per dag besteld, Los, per punt en totaal; zonder punten telt besteld alles."""
    cells: list[str] = []
    for day in days:
        dq = product.per_day.get(day) or DayQuantities()
        besteld = dq.klant_qty if punten else dq.order_qty
        per_punt = [_num(_punt_aantal(dq, naam)) for naam in punten]
        cells += [_num(besteld), _num(dq.stock_qty), *per_punt, _num(dq.total)]
    return cells


def _total_cells(
    ctx: ProductionContext, days: list[date], punten: tuple[str, ...] = ()
) -> list[str]:
    """Totaalrij; het interne deel komt uit dezelfde producten als de dagtotalen."""
    cells: list[str] = []
    for day in days:
        dt = ctx.day_totals.get(day) or TotalData()
        per_punt = [0] * len(punten)
        for cat in ctx.categories:
            for product in cat.products:
                dq = product.per_day.get(day)
                if dq is None:
                    continue
                for index, naam in enumerate(punten):
                    per_punt[index] += _punt_aantal(dq, naam)
        besteld = dt.order - sum(per_punt)
        cells += [_num(besteld), _num(dt.stock), *map(_num, per_punt), _num(dt.total)]
    return cells


def _label_size(
    step: _Step, number_w: float, punten: tuple[str, ...] = (), koppen: _Koppen = VOLUIT
) -> float:
    """Lettergrootte van de kolomkoppen: zo groot als in de kolom past.

    Een puntnaam mag over twee regels; elk woord ervan moet heel in de kolom passen.
    """
    size = min(step.font_size, LABEL_FONT_MAX)
    words = [*koppen.labels, *(word for naam in punten for word in naam.split())]
    # Een kop raakt de kolomlijnen niet: aan beide kanten een punt lucht extra.
    room = number_w - NUMBER_CELL_PADDING - LABEL_AIR

    def widest(at: float) -> float:
        return float(max(stringWidth(word, FONT_BOLD, at) for word in words))

    while size > LABEL_FONT_MIN and widest(size) > room:
        size -= 0.5
    return size


def _today_commands(
    day_index: int, size: float, c: PDFColors, cols: int = COLS_PER_DAY
) -> list[Any]:
    """Markering van vandaag: huisstijlkleur in de dagkop, lichte tint in de kolommen.

    Niet alleen kleur: de lijn om het blok (en het woord "vandaag" in de kop) maakt
    de dag ook op een zwart-witprinter herkenbaar.
    """
    first = FIRST_NUMBER_COL + day_index * cols
    last = first + cols - 1
    return [
        ("BACKGROUND", (first, 0), (last, 0), c.accent),
        ("FONTSIZE", (first, 0), (last, 0), size),
        ("BACKGROUND", (first, 1), (last, -2), c.accent_light),
        ("BOX", (first, 0), (last, -1), TODAY_BOX, c.text),
    ]


def _table_style(
    category_rows: list[int],
    day_count: int,
    step: _Step,
    c: PDFColors,
    *,
    label_size: float,
    today: list[Any],
    cols: int = COLS_PER_DAY,
) -> TableStyle:
    line = (0.25, c.text_light)
    style: list[Any] = [
        ("FONTNAME", (0, 0), (-1, -1), FONT),
        ("FONTSIZE", (0, 0), (-1, -1), step.font_size),
        ("LEADING", (0, 0), (-1, -1), step.leading),
        ("TEXTCOLOR", (0, 0), (-1, -1), c.text),
        ("TOPPADDING", (0, 0), (-1, -1), step.padding),
        ("BOTTOMPADDING", (0, 0), (-1, -1), step.padding),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (FIRST_NUMBER_COL, 0), (-1, -1), "CENTER"),
        ("LEFTPADDING", (FIRST_NUMBER_COL, 0), (-1, -1), 1),
        ("RIGHTPADDING", (FIRST_NUMBER_COL, 0), (-1, -1), 1),
        ("LEFTPADDING", (NAME_COL, HEADER_ROWS), (NAME_COL, -2), 6),
        ("LINEABOVE", (0, 0), (-1, -1), *line),
        ("LINEBELOW", (0, 0), (-1, -1), *line),
        ("LINEBEFORE", (0, 0), (0, -1), *line),
        ("LINEAFTER", (-1, 0), (-1, -1), *line),
        ("LINEBEFORE", (FIRST_NUMBER_COL, 0), (-1, -1), *line),
        # Kop: dagnaam boven Besteld, Los, de punten en Totaal
        ("SPAN", (0, 0), (NAME_COL, 1)),
        ("FONTNAME", (0, 0), (-1, 1), FONT_BOLD),
        ("BACKGROUND", (0, 0), (-1, 1), c.background_dark),
        ("LINEBELOW", (0, 1), (-1, 1), 1.5, c.accent),
        ("FONTSIZE", (FIRST_NUMBER_COL, 0), (-1, 0), min(step.font_size, DAY_FONT_MAX)),
        ("FONTSIZE", (FIRST_NUMBER_COL, 1), (-1, 1), label_size),
        ("LEADING", (FIRST_NUMBER_COL, 1), (-1, 1), label_size * 1.2),
        # Totaalrij
        ("SPAN", (0, -1), (NAME_COL, -1)),
        ("FONTNAME", (0, -1), (-1, -1), FONT_BOLD),
        ("BACKGROUND", (0, -1), (-1, -1), c.background_dark),
        ("TEXTCOLOR", (0, -1), (-1, -1), c.text_accent),
        ("LINEABOVE", (0, -1), (-1, -1), 1.5, c.accent),
    ]
    for index in range(day_count):
        first = FIRST_NUMBER_COL + index * (cols + 1)
        vakje = first + cols
        totaal = vakje - 1
        style += [
            ("SPAN", (first, 0), (vakje, 0)),
            # De kop Totaal staat ook boven het vakje.
            ("SPAN", (totaal, 1), (vakje, 1)),
            # Dikke lijn tussen de dagen; de Totaal-kolom is waar de bakker op afgaat.
            ("LINEBEFORE", (first, 0), (first, -1), 1.5, c.accent),
            ("FONTNAME", (totaal, HEADER_ROWS), (totaal, -1), FONT_BOLD),
            ("BACKGROUND", (totaal, HEADER_ROWS), (vakje, -2), c.background_light),
        ]
    # Vandaag na de dagblokken (de tint wint van het Totaal-vlak), voor de categorieregels
    # (die lopen over de volle breedte door).
    style += today
    for row_idx in category_rows:
        style += [
            ("SPAN", (0, row_idx), (-1, row_idx)),
            ("FONTNAME", (0, row_idx), (-1, row_idx), FONT_BOLD),
            ("TEXTCOLOR", (0, row_idx), (-1, row_idx), c.text_accent),
            ("BACKGROUND", (0, row_idx), (-1, row_idx), c.background_light),
        ]
    return TableStyle(style)


def _build_table(
    categories: list[tuple[str, list[ProductData]]],
    ctx: ProductionContext,
    days: list[date],
    *,
    page_width: float,
    long_names: bool,
    step: _Step,
    c: PDFColors,
    punten: tuple[str, ...] = (),
    koppen: _Koppen = VOLUIT,
) -> Table:
    """Tabel voor een reeks dagen: kop, categoriekopjes, productrijen, totaalrij."""
    cols = _cols(punten)
    table_cols = len(days) * (cols + 1)
    product_w, number_w = _column_widths(len(days), page_width, cols, check_col=koppen.check_col)
    name_width = product_w - NAME_CELL_PADDING
    today_index = _today_index(days)
    day_size = min(step.font_size, DAY_FONT_MAX)
    day_room = cols * number_w + koppen.check_col - 2 * NUMBER_CELL_PADDING
    titles = [
        _day_title(
            day,
            LONG_DAY_FORMAT if long_names else SHORT_DAY_FORMAT,
            is_today=index == today_index,
            room=day_room,
            size=day_size,
        )
        for index, day in enumerate(days)
    ]

    label_size = _label_size(step, number_w, punten, koppen)
    punt_labels = tuple(
        _punt_label(naam, label_size, number_w - NUMBER_CELL_PADDING - LABEL_AIR) for naam in punten
    )
    data = _header_rows([title for title, _size in titles], punt_labels, koppen)
    category_rows: list[int] = []
    # Pakbonmaat: het vakje is zo groot als de letter.
    box = min(step.font_size, CHECK_SIZE_MAX, koppen.check_col - 2 * CHECK_EDGE_SMAL)

    def met_vakjes(cells: list[str], vakje: bool) -> list[Any]:
        """Per dag na Totaal de vakjeskolom; een dag zonder iets te bakken blijft leeg."""
        out: list[Any] = []
        for start in range(0, len(cells), cols):
            dag = cells[start : start + cols]
            out += [*dag, _Vakje(box, c.text) if vakje and dag[-1] else ""]
        return out

    for cat_name, products in categories:
        data.append([fit_text(cat_name, FONT_BOLD, step.font_size, name_width)] + [""] * table_cols)
        category_rows.append(len(data) - 1)
        for product in products:
            lines = _name_lines(product.product_name, step.font_size, name_width)
            cells = _product_cells(product, days, punten)
            data.append(["\n".join(lines), *met_vakjes(cells, vakje=True)])
    data.append(["Totaal", *met_vakjes(_total_cells(ctx, days, punten), vakje=False)])

    today: list[Any] = []
    if today_index is not None:
        today = _today_commands(today_index, titles[today_index][1], c, cols + 1)
    table = Table(
        data,
        colWidths=[product_w] + ([number_w] * cols + [koppen.check_col]) * len(days),
        repeatRows=HEADER_ROWS,
    )
    table.setStyle(
        _table_style(
            category_rows,
            len(days),
            step,
            c,
            label_size=label_size,
            today=today,
            cols=cols,
        )
    )
    return table


def _verdeel(days: list[date], per_table: int, *, evenly: bool) -> list[list[date]]:
    """Dagen per tabel. Met punten gelijk verdeeld (3+2+2, geen dag alleen op een vel)."""
    if not evenly:
        return [days[i : i + per_table] for i in range(0, len(days), per_table)]
    count = -(-len(days) // per_table)
    size, extra = divmod(len(days), count)
    chunks, start = [], 0
    for index in range(count):
        end = start + size + (1 if index < extra else 0)
        chunks.append(days[start:end])
        start = end
    return chunks


def _story(ctx: ProductionContext, pagesize: tuple[float, float], c: PDFColors) -> list[Any]:
    """De inhoud tussen kop en voet: de tabel per reeks dagen, of de lege melding."""
    days = ctx.days
    page_width, page_height = pagesize
    punten = _punten(ctx)
    portrait, per_table, koppen = _indeling(days, punten)

    categories = _visible_categories(ctx)
    if not categories:
        empty_style = ParagraphStyle(
            "PlEmpty", fontName=FONT, fontSize=11, leading=14, textColor=c.text
        )
        return [Paragraph("Geen productie voor deze periode.", empty_style)]

    chunks = _verdeel(days, per_table, evenly=bool(punten))
    names = [p.product_name for _name, products in categories for p in products]
    product_w, number_w = _column_widths(
        len(chunks[0]), page_width, _cols(punten), check_col=koppen.check_col
    )
    # Met punten kan de kopregel een tweede regel krijgen: reken hem als vaste rij mee.
    fixed_rows = len(categories) + 1 + (1 if punten else 0)
    step = _pick_step(names, fixed_rows, product_w, number_w, page_height)
    story: list[Any] = []
    for index, chunk in enumerate(chunks):
        if index:
            story.append(PageBreak())
        story.append(
            _build_table(
                categories,
                ctx,
                chunk,
                page_width=page_width,
                long_names=portrait and len(days) <= 2,
                step=step,
                c=c,
                punten=punten,
                koppen=koppen,
            )
        )
    return story


def _render(
    story: list[Any],
    kop: Kop,
    c: PDFColors,
    pagesize: tuple[float, float],
    total: int | None,
) -> tuple[bytes, int]:
    """Maak de pdf op; geeft de bytes en het aantal bladen terug."""
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=pagesize,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN + HEADER_BLOCK_HEIGHT,
        bottomMargin=MARGIN + FOOTER_BLOCK_HEIGHT,
        title="Productielijst",
    )
    draw = page_drawer(kop, c, pagesize, total)
    doc.build(story, onFirstPage=draw, onLaterPages=draw)
    return buf.getvalue(), int(doc.page)


def generate_productielijst_pdf(ctx: ProductionContext, tenant: Tenant) -> bytes:
    """Productielijst als PDF-bytes: per dag in ctx.days een blok kolommen (drie plus punten)."""
    days = ctx.days
    portrait, _per_table, _koppen = _indeling(days, _punten(ctx))
    pagesize = A4 if portrait else landscape(A4)
    c = load_colors(tenant=tenant)
    # Het vel is een momentopname (ook als het 's nachts vanzelf uit de printer komt).
    stamp = date_format(timezone.localtime(), "D j b H:i")
    kop = build_kop(tenant, period=_period_label(days), stamp=stamp)

    # Twee rondes: pas na de eerste is bekend hoeveel bladen het zijn ("Blad 1 van 2").
    _pdf, pages = _render(_story(ctx, pagesize, c), kop, c, pagesize, total=None)
    pdf, _pages = _render(_story(ctx, pagesize, c), kop, c, pagesize, total=pages)
    return pdf
