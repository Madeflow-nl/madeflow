"""Unit tests voor `SplittableBandedPanel` Flowable.

Geen DB-interactie, geen context. Test wrap/split/draw contract in isolatie.
"""

from __future__ import annotations

from io import BytesIO

from django.test import SimpleTestCase
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Flowable, Paragraph

from orders.pdf.flowables import SplittableBandedPanel


class _FixedInner(Flowable):  # type: ignore[misc]
    """Testdouble: rapporteert vaste wrap-output, optioneel splitsbaar."""

    def __init__(self, w: float, h: float, split_pieces: int = 0) -> None:
        super().__init__()
        self._w = w
        self._h = h
        self._split_pieces = split_pieces

    def wrap(self, avail_w: float, avail_h: float) -> tuple[float, float]:
        self.width = self._w
        self.height = self._h
        return self._w, self._h

    def split(self, avail_w: float, avail_h: float) -> list[Flowable]:
        if self._split_pieces <= 0:
            return []
        return [
            _FixedInner(self._w, self._h / self._split_pieces) for _ in range(self._split_pieces)
        ]

    def draw(self) -> None:
        pass


class SplittableBandedPanelTests(SimpleTestCase):
    """Contract-tests voor wrap/split/draw van SplittableBandedPanel."""

    def setUp(self) -> None:
        self.bg = colors.HexColor("#f4e8d4")
        self.band = colors.HexColor("#c9a961")

    def _make_panel(self, inner: Flowable, **overrides: object) -> SplittableBandedPanel:
        defaults: dict[str, object] = {
            "bg_color": self.bg,
            "band_color": self.band,
            "band_w": 1 * mm,
            "corner_radius": 6,
            "pad_top": 6,
            "pad_bottom": 6,
            "pad_left": 8,
            "pad_right": 8,
        }
        defaults.update(overrides)
        return SplittableBandedPanel(inner, **defaults)  # type: ignore[arg-type]

    def test_wrap_returns_outer_dimensions_plus_padding(self) -> None:
        inner = _FixedInner(100, 50)
        panel = self._make_panel(inner)
        w, h = panel.wrap(500, 500)
        expected_w = 100 + 1 * mm + 8 + 8
        expected_h = 50 + 6 + 6
        self.assertAlmostEqual(w, expected_w, places=3)
        self.assertAlmostEqual(h, expected_h, places=3)

    def test_split_propagates_to_inner(self) -> None:
        inner = _FixedInner(100, 200, split_pieces=2)
        panel = self._make_panel(inner)
        pieces = panel.split(500, 500)
        self.assertEqual(len(pieces), 2)
        first, second = pieces
        assert isinstance(first, SplittableBandedPanel)
        assert isinstance(second, SplittableBandedPanel)
        self.assertTrue(first.top_rounded)
        self.assertFalse(first.bottom_rounded)
        self.assertFalse(second.top_rounded)
        self.assertTrue(second.bottom_rounded)

    def test_split_with_three_pieces(self) -> None:
        inner = _FixedInner(100, 300, split_pieces=3)
        panel = self._make_panel(inner)
        pieces = panel.split(500, 500)
        self.assertEqual(len(pieces), 3)
        first, middle, last = pieces
        assert isinstance(first, SplittableBandedPanel)
        assert isinstance(middle, SplittableBandedPanel)
        assert isinstance(last, SplittableBandedPanel)
        self.assertTrue(first.top_rounded)
        self.assertFalse(first.bottom_rounded)
        self.assertFalse(middle.top_rounded)
        self.assertFalse(middle.bottom_rounded)
        self.assertFalse(last.top_rounded)
        self.assertTrue(last.bottom_rounded)

    def test_split_returns_empty_when_inner_cannot_split(self) -> None:
        inner = _FixedInner(100, 50, split_pieces=0)
        panel = self._make_panel(inner)
        self.assertEqual(panel.split(500, 500), [])

    def test_draw_smoke(self) -> None:
        style = ParagraphStyle("test", fontName="Helvetica", fontSize=9)
        inner = Paragraph("hello", style)
        panel = self._make_panel(inner)
        panel.wrap(200, 100)

        buf = BytesIO()
        canvas = Canvas(buf)
        panel.drawOn(canvas, 0, 0)
        canvas.showPage()
        canvas.save()
        out = buf.getvalue()
        self.assertTrue(out.startswith(b"%PDF-"))
        self.assertGreater(len(out), 200)
