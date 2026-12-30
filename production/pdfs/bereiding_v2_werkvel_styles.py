"""Maatvoering en tekststijlen van het werkvel, per trede van de letterladder.

Het werkvel probeert alles op zo weinig mogelijk vellen te krijgen door de
letter stap voor stap kleiner te zetten. Elke trede is een complete set maten:
lettergrootte, celpadding en kolombreedtes schalen samen mee, zodat een
kleinere letter ook echt een kleiner vel oplevert en niet alleen dunnere tekst
in dezelfde kolommen.

Kleuren komen uitsluitend uit `PDFColors` (de tenant-branding) plus zwart voor
bodytekst. Geen hex-literal in dit bestand; dat wordt door een test bewaakt.
"""

from __future__ import annotations

from dataclasses import dataclass

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm

from orders.pdf.fonts import FONT, FONT_BOLD, FONT_MEDIUM, FONT_SEMIBOLD
from orders.pdf.shared import A4_HEIGHT, A4_WIDTH, PDFColors

# Liggend A4: de lange zijde is de breedte.
PAGE_W = A4_HEIGHT
PAGE_H = A4_WIDTH
MARGIN = 8 * mm

# SimpleDocTemplate houdt zelf 6pt over aan elke kant van het frame. Zonder
# die 12pt in het budget kiest de ladder een trede te groot en valt er stil
# een tweede vel; dat kostte in het prototype een ronde.
FRAME_PAD = 12.0

USABLE_W = PAGE_W - 2 * MARGIN - FRAME_PAD
USABLE_H = PAGE_H - 2 * MARGIN - FRAME_PAD

GAP = 3 * mm

# (bodygrootte in punten, padding-factor). Van ruim naar krap; de laatste
# trede houdt dezelfde letter maar haalt de lucht uit de cellen. Kleiner dan
# 5,5pt gaan we nooit: dan liever een tweede vel.
LADDER: list[tuple[float, float]] = [
    (8.0, 0.22),
    (7.25, 0.22),
    (6.5, 0.22),
    (6.0, 0.22),
    (5.5, 0.22),
    (5.5, 0.10),
]


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class Trede:
    """Eén stap van de letterladder, met alle maten die eruit volgen."""

    body: float
    pad_factor: float

    @property
    def pad(self) -> float:
        return self.body * self.pad_factor

    @property
    def label_w(self) -> float:
        """Kolom met de ingredientnaam."""
        return _clamp(self.body * 4.0 * mm, 26 * mm, 32 * mm)

    @property
    def total_w(self) -> float:
        """Kolom met het totaal over alle producten."""
        return _clamp(self.body * 2.3 * mm, 14 * mm, 18 * mm)

    @property
    def product_w(self) -> float:
        """Kolom per product binnen een familie."""
        return _clamp(self.body * 3.3 * mm, 18 * mm, 36 * mm)

    @property
    def loose_w(self) -> float:
        """Breedte van een los recept (twee kolommen samen).

        De bodem van 36 mm is geen smaak maar een eis: smaller breekt het
        gespatieerde "S U B T O T A A L" over twee regels.
        """
        return _clamp(self.body * 6.5 * mm, 36 * mm, 50 * mm)


def ladder() -> list[Trede]:
    """De ladder als Trede-objecten, van ruim naar krap."""
    return [Trede(body=body, pad_factor=factor) for body, factor in LADDER]


def build_styles(c: PDFColors, trede: Trede) -> dict[str, ParagraphStyle]:
    """Tekststijlen voor één trede.

    De sleutels `col_l`, `col_r`, `pn`, `pq`, `sec`, `ref`, `ing` en `sub`
    heten precies zoals in de proceskaart, zodat de bestaande rij-builder
    zonder aanpassing werkt.

    Bodytekst is zwart: dat leest 's nachts bij kunstlicht het rustigst. Het
    tenant-accent is voorbehouden aan de plekken waar het oog naartoe moet:
    koppen, de totaal-kolom en de subtotalen.
    """
    body = trede.body
    accent, muted = c.text_accent, c.text_light

    def ps(
        name: str,
        size: float,
        color: object,
        font: str = FONT,
        align: int = TA_LEFT,
        **kw: object,
    ) -> ParagraphStyle:
        return ParagraphStyle(
            name,
            fontName=font,
            fontSize=size,
            textColor=color,
            leading=size + 2,
            alignment=align,
            **kw,
        )

    return {
        # Familie- en losse tabellen
        "col_l": ps("col_l", body * 0.9, accent, FONT_SEMIBOLD, TA_LEFT),
        "col_r": ps("col_r", body * 0.9, accent, FONT_SEMIBOLD, TA_RIGHT),
        "pn": ps("pn", body * 1.1, colors.black, FONT_SEMIBOLD, TA_CENTER),
        "pq": ps("pq", body * 0.8, muted, FONT, TA_CENTER),
        "sec": ps("sec", body, accent, FONT_BOLD),
        "ref": ps("ref", body, accent, FONT_MEDIUM, leftIndent=body),
        "ing": ps("ing", body, colors.black),
        "sub": ps("sub", body * 1.35, accent, FONT_SEMIBOLD),
        "sub_loose": ps("sub_loose", body * 1.15, accent, FONT_SEMIBOLD),
        "loose_t": ps("loose_t", body * 1.1, colors.black, FONT_SEMIBOLD),
        "loose_q": ps("loose_q", body * 0.8, muted),
        # Kop en totalenstrook (gebruikt vanaf de samenstelling)
        "title": ps("title", body * 1.8, accent, FONT_BOLD),
        "meta": ps("meta", body * 1.1, muted, FONT, TA_RIGHT),
        "lbl": ps("lbl", body * 0.9, accent, FONT_SEMIBOLD),
        "strip": ps("strip", body * 0.95, colors.black),
    }
