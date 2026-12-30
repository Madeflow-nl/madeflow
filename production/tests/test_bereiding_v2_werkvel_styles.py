"""Tests voor de maatvoering en kleuren van het werkvel, per trede."""

from __future__ import annotations

import re
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.units import mm

from core.test_base import MadeFlowTestCase
from orders.pdf.shared import load_colors
from production.pdfs import bereiding_v2_werkvel_styles
from production.pdfs.bereiding_v2_werkvel_styles import build_styles, ladder


class LadderTests(MadeFlowTestCase):
    """De letterladder loopt van ruim naar krap en heeft een vloer."""

    def test_rungs_run_from_wide_to_tight(self) -> None:
        rungs = ladder()

        sizes = [(rung.body, rung.pad_factor) for rung in rungs]
        self.assertEqual(sizes, sorted(sizes, reverse=True))

    def test_smallest_rung_stays_at_the_floor_of_five_and_a_half_point(self) -> None:
        """Kleiner dan 5,5pt gaan we niet; dan liever een tweede vel."""
        self.assertEqual(min(rung.body for rung in ladder()), 5.5)

    def test_last_rung_saves_space_by_squeezing_the_padding_not_the_letter(self) -> None:
        one_but_last, last = ladder()[-2], ladder()[-1]

        self.assertEqual(last.body, one_but_last.body)
        self.assertLess(last.pad, one_but_last.pad)

    def test_columns_stay_within_their_bounds_on_every_rung(self) -> None:
        for rung in ladder():
            with self.subTest(body=rung.body, pad=rung.pad_factor):
                self.assertGreaterEqual(rung.product_w, 18 * mm)
                self.assertLessEqual(rung.product_w, 36 * mm)
                self.assertGreaterEqual(rung.label_w, 26 * mm)
                self.assertLessEqual(rung.label_w, 32 * mm)
                self.assertGreaterEqual(rung.loose_w, 36 * mm)
                self.assertLessEqual(rung.loose_w, 50 * mm)

    def test_a_tighter_rung_is_never_wider(self) -> None:
        rungs = ladder()

        widths = [rung.product_w for rung in rungs]
        self.assertEqual(widths, sorted(widths, reverse=True))


class WerkvelStyleTests(MadeFlowTestCase):
    """Kleurgebruik: zwart voor het lezen, tenant-accent voor het vinden."""

    def test_body_text_is_black_and_accent_only_on_focus_points(self) -> None:
        c = load_colors(tenant=self.tenant)

        s = build_styles(c, ladder()[0])

        self.assertEqual(s["ing"].textColor, colors.black)
        self.assertEqual(s["pn"].textColor, colors.black)
        self.assertEqual(s["sec"].textColor, c.text_accent)
        self.assertEqual(s["sub"].textColor, c.text_accent)
        self.assertEqual(s["col_l"].textColor, c.text_accent)

    def test_font_sizes_scale_with_the_rung(self) -> None:
        c = load_colors(tenant=self.tenant)

        ruim = build_styles(c, ladder()[0])
        krap = build_styles(c, ladder()[-1])

        self.assertLess(krap["ing"].fontSize, ruim["ing"].fontSize)
        self.assertLess(krap["sub"].fontSize, ruim["sub"].fontSize)

    def test_every_style_leaves_room_under_its_letter(self) -> None:
        """Leading kleiner dan de letter geeft over elkaar lopende regels."""
        s = build_styles(load_colors(tenant=self.tenant), ladder()[-1])

        for key, style in s.items():
            with self.subTest(style=key):
                self.assertGreater(style.leading, style.fontSize)

    def test_no_hex_literal_in_the_styles_module(self) -> None:
        """Kleuren horen uit de tenant-branding te komen, niet uit de code."""
        source = Path(str(bereiding_v2_werkvel_styles.__file__)).read_text()

        self.assertIsNone(re.search(r"#[0-9a-fA-F]{6}\b", source))
