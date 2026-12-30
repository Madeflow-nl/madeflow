"""Productkiezer bouwt één weergave (PLAN_KASSA_HANDHELD COMMIT_3).

Tegels en lijst stonden allebei in de DOM (x-show verborg er één): elk product twee keer. Nu
staan ze elk in een <template x-if>, zodat Alpine alleen de actieve weergave bouwt. Geldt voor
de kassa en de backoffice-kiezer (zelfde include).
"""

import re

from django.template import Context, Template
from django.test import SimpleTestCase


def _render(kassa_tegel: bool) -> str:
    bron = '{% include "orders/_product_picker.html" with kassa_tegel=k %}'
    return Template(bron).render(Context({"k": kassa_tegel}))


def _weergave(html: str, voorwaarde: str) -> str:
    """De inhoud van <template x-if="voorwaarde"> tot de bijbehorende </template>."""
    start = html.index(f'<template x-if="{voorwaarde}">')
    diepte, pos = 0, start
    for m in re.finditer(r"<template\b|</template>", html[start:]):
        diepte += 1 if m.group(0) == "<template" else -1
        if diepte == 0:
            pos = start + m.end()
            break
    return html[start:pos]


class KiezerEenWeergaveTests(SimpleTestCase):
    def test_tegels_en_lijst_elk_in_een_eigen_x_if(self) -> None:
        for kassa in (True, False):
            with self.subTest(kassa=kassa):
                html = _render(kassa)
                tegels = _weergave(html, "useTileView")
                lijst = _weergave(html, "!useTileView")
                self.assertIn('class="pos-product-grid"', tegels)
                self.assertNotIn("pos-product-list", tegels)
                self.assertIn('class="pos-product-list"', lijst)
                self.assertNotIn("pos-product-grid", lijst)

    def test_geen_verborgen_tweede_weergave_meer(self) -> None:
        html = _render(True)
        self.assertNotRegex(html, r'x-show="[^"]*useTileView')

    def test_lege_staat_en_losse_verkoop_in_beide_weergaven(self) -> None:
        # Misbruik: zoeken zonder resultaat en Losse verkoop mogen niet wegvallen.
        html = _render(True)
        for voorwaarde in ("useTileView", "!useTileView"):
            with self.subTest(weergave=voorwaarde):
                stuk = _weergave(html, voorwaarde)
                self.assertIn('class="pos-empty"', stuk)
                self.assertIn("diversenTileClick()", stuk)
