"""Bestelling bouwt zijn kiezer pas bij het openen (PLAN_KASSA_HANDHELD COMMIT_5).

Het Bestelling-paneel staat altijd in de DOM; zijn kiezer bouwde bij opstart mee (een derde van
de elementen). Nu staat de kiezer in een x-if die pas aangaat bij de eerste keer openen, en
blijft hij daarna staan (snel heen en weer wisselen bouwt hem niet opnieuw).
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from core.test_base import MadeFlowTestCase
from kassa.tests_korting_verkooppaden import _kassier

_BASIS = Path(settings.BASE_DIR)


class LuiStartenBronTests(SimpleTestCase):
    def test_bestelling_kiezer_staat_in_een_x_if_op_het_openen(self) -> None:
        tekst = (_BASIS / "templates/kassa/bestelling.html").read_text()
        blok = re.search(
            r'<div x-data="\{ kiezerAan: false \}"\s+'
            r'@kassa:bestelling-show\.window="kiezerAan = true">\s*'
            r'<template x-if="kiezerAan">\s*<div x-data="kassaKiezerGroepen\(productPicker\(',
            tekst,
        )
        self.assertIsNotNone(blok)

    def test_paneelwissel_meldt_het_openen_van_bestelling(self) -> None:
        shell = (_BASIS / "kassa/templates/kassa/shell.html").read_text()
        self.assertRegex(
            shell,
            r'if \(name === "bestelling"\) \{\s*'
            r'window\.dispatchEvent\(new CustomEvent\("kassa:bestelling-show"\)\);',
        )

    def test_kiezer_gaat_niet_meer_uit(self) -> None:
        # Misbruik: heen en weer wisselen mag de kiezer niet afbreken en opnieuw bouwen.
        tekst = (_BASIS / "templates/kassa/bestelling.html").read_text()
        self.assertNotIn("kiezerAan = false", tekst)


class PanelenLaterStartenTests(SimpleTestCase):
    """Bestelling, Afhalen en Geschiedenis starten pas bij het eerste openen (C10f, L2s ~420 ms)."""

    def test_wortels_wachten_met_x_ignore(self) -> None:
        for pad, data in (
            ("templates/kassa/bestelling.html", "kassaBestelling()"),
            ("templates/kassa/afhalen.html", "kassaAfhalen()"),
            ("templates/kassa/geschiedenis.html", "kassaGeschiedenis()"),
        ):
            with self.subTest(pad=pad):
                tekst = (_BASIS / pad).read_text()
                self.assertRegex(tekst, rf'x-data="{re.escape(data)}"\s+x-ignore\s+data-k-later')

    def test_orders_panelen_starten_zonder_x_init(self) -> None:
        # Alpine roept init() zelf aan; x-init="init()" erbij startte ze twee keer (vier laadverzoeken).
        for pad in ("templates/kassa/afhalen.html", "templates/kassa/geschiedenis.html"):
            with self.subTest(pad=pad):
                self.assertNotIn('x-init="init()"', (_BASIS / pad).read_text())

    def test_verkoop_start_meteen(self) -> None:
        self.assertNotIn("data-k-later", (_BASIS / "templates/kassa/verkoop.html").read_text())

    def test_paneelwissel_start_het_paneel_voor_de_show_events(self) -> None:
        shell = (_BASIS / "kassa/templates/kassa/shell.html").read_text()
        self.assertIn('w.removeAttribute("x-ignore");', shell)
        self.assertIn("delete w._x_ignore;", shell)
        self.assertIn("Alpine.initTree(w);", shell)
        # Vóór Alpine klaar is niets starten, daarna het open paneel alsnog.
        self.assertIn(
            'document.addEventListener("alpine:initialized", function () {\n'
            "                alpineKlaar = true;",
            shell,
        )
        toon = shell[shell.index("function showPanel(name)") :]
        self.assertLess(toon.index("startLater(p)"), toon.index('"kassa:afhalen-show"'))


@override_settings(ALLOWED_HOSTS=["*"])
class LuiStartenSchermTests(MadeFlowTestCase):
    kassa_host: str

    def test_verkoop_kiezer_staat_direct_in_de_dom(self) -> None:
        kassa = _kassier(self, "kassalui")
        html = kassa.get("/", HTTP_HOST=self.kassa_host).content.decode()
        verkoop = html.split('data-panel="verkoop"', 1)[1].split('data-panel="bestelling"', 1)[0]
        bestelling = html.split('data-panel="bestelling"', 1)[1].split('data-panel="afhalen"', 1)[0]
        # Sinds C10b omhuld door kassaKiezerGroepen(...) (tegels per categorie).
        self.assertIn('x-data="kassaKiezerGroepen(productPicker(', verkoop)
        self.assertNotRegex(
            verkoop, r'<template x-if="kiezerAan">\s*<div x-data="kassaKiezerGroepen\('
        )
        self.assertRegex(
            bestelling, r'<template x-if="kiezerAan">\s*<div x-data="kassaKiezerGroepen\('
        )
