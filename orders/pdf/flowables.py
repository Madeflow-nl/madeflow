"""Custom ReportLab Flowables voor factuur- en pakbon-PDFs.

`SplittableBandedPanel` is een Flowable die panel-decoratie (gouden band,
achtergrondkleur, afgeronde hoeken) zelf tekent en splitsing over pagina-einden
doorgeeft aan de inner-flowable. Vervangt `orders.pdf.shared.build_panel` voor
content-blokken die over pagina's moeten kunnen doorlopen.

Introduction in COMMIT_2 van PLAN_PDF_PANEL_DOORLOOP. In COMMIT_5 wordt dit
module het enige panel-mechanisme; `build_panel` verdwijnt dan uit `shared.py`.
"""

from __future__ import annotations

from typing import Any

from reportlab.lib.colors import Color
from reportlab.lib.units import mm
from reportlab.platypus import Flowable


class SplittableBandedPanel(Flowable):  # type: ignore[misc]
    """Panel met gouden band en achtergrond dat over pagina-einden mag splitsen.

    Wrapt een inner-flowable (meestal een `Table`). Bij splitsing krijgt de
    eerste helft `bottom_rounded=False`, de laatste `top_rounded=False`, en
    middelste pieces beide op False. Styling wordt transparant op elke helft
    opnieuw toegepast.
    """

    def __init__(
        self,
        inner: Flowable,
        bg_color: Color,
        band_color: Color,
        *,
        band_w: float = 1 * mm,
        corner_radius: float = 6,
        pad_top: float = 6,
        pad_bottom: float = 6,
        pad_left: float = 8,
        pad_right: float = 8,
        top_rounded: bool = True,
        bottom_rounded: bool = True,
    ) -> None:
        super().__init__()
        self.inner = inner
        self.bg_color = bg_color
        self.band_color = band_color
        self.band_w = band_w
        self.corner_radius = corner_radius
        self.pad_top = pad_top
        self.pad_bottom = pad_bottom
        self.pad_left = pad_left
        self.pad_right = pad_right
        self.top_rounded = top_rounded
        self.bottom_rounded = bottom_rounded
        self._inner_w: float = 0
        self._inner_h: float = 0
        # Match Tables (default hAlign=CENTER): classic build_panel wrapt in een
        # Table die door Platypus gecentreerd wordt in de frame-content-area.
        # Wanneer panel.width >= frame.content_width lost die CENTER-positionering
        # de standaard 6pt frame-padding op. LEFT zou 6pt naar binnen inspringen
        # ten opzichte van de adres/header-blokken (ook Tables).
        self.hAlign = "CENTER"

    def _inner_avail(self, avail_w: float, avail_h: float) -> tuple[float, float]:
        iw = max(0.0, avail_w - self.band_w - self.pad_left - self.pad_right)
        ih = max(0.0, avail_h - self.pad_top - self.pad_bottom)
        return iw, ih

    def wrap(self, avail_w: float, avail_h: float) -> tuple[float, float]:
        iw, ih = self._inner_avail(avail_w, avail_h)
        inner_w, inner_h = self.inner.wrap(iw, ih)
        self._inner_w = inner_w
        self._inner_h = inner_h
        self.width = inner_w + self.band_w + self.pad_left + self.pad_right
        self.height = inner_h + self.pad_top + self.pad_bottom
        return self.width, self.height

    def split(self, avail_w: float, avail_h: float) -> list[Flowable]:
        iw, ih = self._inner_avail(avail_w, avail_h)
        if iw <= 0 or ih <= 0:
            return []
        pieces = self.inner.split(iw, ih)
        if not pieces:
            return []
        if len(pieces) == 1:
            return [self._clone(pieces[0])]
        result: list[Flowable] = []
        last = len(pieces) - 1
        for i, piece in enumerate(pieces):
            top = self.top_rounded if i == 0 else False
            bottom = self.bottom_rounded if i == last else False
            result.append(self._clone(piece, top_rounded=top, bottom_rounded=bottom))
        return result

    def _clone(self, new_inner: Flowable, **overrides: Any) -> SplittableBandedPanel:
        kwargs: dict[str, Any] = {
            "inner": new_inner,
            "bg_color": self.bg_color,
            "band_color": self.band_color,
            "band_w": self.band_w,
            "corner_radius": self.corner_radius,
            "pad_top": self.pad_top,
            "pad_bottom": self.pad_bottom,
            "pad_left": self.pad_left,
            "pad_right": self.pad_right,
            "top_rounded": self.top_rounded,
            "bottom_rounded": self.bottom_rounded,
        }
        kwargs.update(overrides)
        return SplittableBandedPanel(**kwargs)

    def draw(self) -> None:
        c = self.canv
        w, h = self.width, self.height
        # Asymmetric radii om classic's ROUNDEDCORNERS-gedrag exact te matchen:
        # ReportLab clampt in een Table de hoekradius tot de breedte van de
        # eerste kolom. Onze band = 1mm = 2.83pt, dus linker-hoeken krijgen
        # band_w-radius en rechter-hoeken de volle corner_radius.
        r_right = min(self.corner_radius, w / 2, h / 2)
        r_left = min(self.corner_radius, self.band_w, h / 2)

        c.saveState()
        # Clip tegen de afgeronde outline zodat achtergrond, band én
        # inner-content allemaal binnen dezelfde (evt. gemengde) afronding
        # blijven. Zonder deze clip tekent de inner Table zijn cel-
        # achtergronden (header/totals-row) door de rechter afgeronde hoeken.
        clip = c.beginPath()
        if self.top_rounded and self.bottom_rounded:
            self._build_rounded_rect_path(clip, w, h, r_left, r_right)
        elif not self.top_rounded and not self.bottom_rounded:
            clip.rect(0, 0, w, h)
        else:
            self._build_mixed_path(clip, w, h, r_left, r_right)
        c.clipPath(clip, stroke=0, fill=0)

        c.setFillColor(self.bg_color)
        c.setStrokeColor(self.bg_color)
        c.rect(0, 0, w, h, stroke=0, fill=1)

        c.setFillColor(self.band_color)
        c.setStrokeColor(self.band_color)
        c.rect(0, 0, self.band_w, h, stroke=0, fill=1)

        self.inner.drawOn(c, self.band_w + self.pad_left, self.pad_bottom)
        c.restoreState()

    @staticmethod
    def _build_rounded_rect_path(p: Any, w: float, h: float, r_left: float, r_right: float) -> None:
        """Pad voor een rechthoek met asymmetrische hoekradii (links/rechts)."""
        p.moveTo(r_left, 0)
        p.lineTo(w - r_right, 0)
        p.arcTo(w - 2 * r_right, 0, w, 2 * r_right, startAng=270, extent=90)
        p.lineTo(w, h - r_right)
        p.arcTo(w - 2 * r_right, h - 2 * r_right, w, h, startAng=0, extent=90)
        p.lineTo(r_left, h)
        p.arcTo(0, h - 2 * r_left, 2 * r_left, h, startAng=90, extent=90)
        p.lineTo(0, r_left)
        p.arcTo(0, 0, 2 * r_left, 2 * r_left, startAng=180, extent=90)
        p.close()

    def _build_mixed_path(self, p: Any, w: float, h: float, r_left: float, r_right: float) -> None:
        """Pad voor panels met alleen boven- OF alleen onder-rounded."""
        if self.top_rounded and not self.bottom_rounded:
            p.moveTo(0, 0)
            p.lineTo(w, 0)
            p.lineTo(w, h - r_right)
            p.arcTo(w - 2 * r_right, h - 2 * r_right, w, h, startAng=0, extent=90)
            p.lineTo(r_left, h)
            p.arcTo(0, h - 2 * r_left, 2 * r_left, h, startAng=90, extent=90)
            p.lineTo(0, 0)
        else:
            p.moveTo(0, r_left)
            p.arcTo(0, 0, 2 * r_left, 2 * r_left, startAng=180, extent=90)
            p.lineTo(w - r_right, 0)
            p.arcTo(w - 2 * r_right, 0, w, 2 * r_right, startAng=270, extent=90)
            p.lineTo(w, h)
            p.lineTo(0, h)
            p.lineTo(0, r_left)
        p.close()
