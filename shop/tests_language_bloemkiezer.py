"""Bloemkiezer: bediening in de paginataal, advies NL (46T024/46T025, besluit productowner 2026-11-17, 1a).

Knop, venster, kruimel, koppen, prijs en de JS-meldingen volgen de taal. Het advies uit
``KEUZES`` (naam, vraag, kort, advies, waarom), de wij-zinnen eromheen en de kennislinks zijn
eigen inhoud van de bakkerij: die blijven NL met ``lang="nl"`` op een niet-NL-pagina.
"""

from __future__ import annotations

import gettext
import re
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from django.utils import translation

from products.services.kennis import zet_kenmerken
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis

NL_LANG = 'lang="nl"'
KNOP = {
    "nl": ("Bloemkiezer", "Welke bloem voor jouw brood?"),
    "en": ("Flour finder", "Which flour for your bread?"),
    "de": ("Mehlfinder", "Welches Mehl für dein Brot?"),
    "fr": ("Guide des farines", "Quelle farine pour votre pain ?"),
}
VENSTER = {
    "nl": (">Welke bloem heb je nodig?</h2>", 'aria-label="Sluiten"', "Meer weten?<span>"),
    "en": (">Which flour do you need?</h2>", 'aria-label="Close"', "Want to know more?<span lang"),
    "de": (">Welches Mehl brauchst du?</h2>", "Mehr erfahren?<span lang"),
    "fr": (">De quelle farine avez-vous besoin ?</h2>", "En savoir plus ?<span lang"),
}


def _plat(html: str) -> str:
    html = " ".join(html.split())
    return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))


@override_settings(ROOT_URLCONF="shop.urls")
class BloemkiezerKnopTests(SimpleTestCase):
    def test_knop_in_vier_talen(self) -> None:
        for taal, (label, vraag) in KNOP.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = render_to_string(
                    "webshop/includes/_bloemkiezer_knop.html",
                    {"tenant": SimpleNamespace(winkelpaginas_aan=True)},
                )
                self.assertIn(f'<span class="bk-knop__label">{label}</span>', html)
                self.assertIn(f'<span class="bk-knop__vraag">{vraag}</span>', html)


class BloemkiezerJsTests(SimpleTestCase):
    def test_laad_en_foutmelding_via_de_js_catalogus(self) -> None:
        bron = (Path(settings.BASE_DIR) / "static/js/webshop/bloemkiezer.js").read_text("utf-8")
        for tekst, fr in (
            ("Even laden...", "Chargement..."),
            ("Dit lukt nu even niet. Probeer het straks opnieuw.", "Réessayez plus tard."),
        ):
            with self.subTest(tekst=tekst):
                self.assertIn(f'gettext("{tekst}")', bron)
                self.assertIn(fr, _js_catalogus_fr().gettext(tekst))


def _js_catalogus_fr() -> gettext.GNUTranslations:
    return gettext.translation(
        "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=["fr"]
    )


class BloemkiezerTaalTests(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        zet_kenmerken(
            self.lennox,
            [{"sleutel": "Type", "waarde": "T55"}, {"sleutel": "Graan", "waarde": "Tarwe"}],
        )
        cache.clear()

    def html(self, path: str, taal: str) -> str:
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = self.client.get(path, HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 200)
        return _plat(response.content.decode())

    def test_venster_bediening_vertaald_advies_nl(self) -> None:
        for taal, teksten in VENSTER.items():
            with self.subTest(taal=taal):
                html = self.html("/bloemkiezer/venster/", taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                lang = f" {NL_LANG}" if taal != "nl" else ""
                self.assertIn(f'<span class="bk-keuze__naam"{lang}>Pizzadeeg</span>', html)
                self.assertIn(f'<div class="bk-advies__tekst"{lang}>', html)
                self.assertIn(f'<h3 class="bk-kop"{lang}>Dit meel gebruiken wij</h3>', html)
                self.assertIn("<strong>Waarom:</strong>", html)

    def test_lege_stand_blijft_nl(self) -> None:
        de = self.html("/bloemkiezer/venster/", "de")
        self.assertIn('<p class="bk-leeg" lang="nl">Hiervoor hebben we nu niets op voorraad.', de)

    def test_keuzepagina_vraag_en_advies_nl_bediening_vertaald(self) -> None:
        """46T025: kruimel, eyebrow en "Iets anders bakken?" vertaald; vraag en keuzes NL."""
        en = self.html("/winkel/bloemkiezer/pizza/", "en")
        self.assertIn('lang="nl">Welke bloem voor pizza?</h1>', en)
        self.assertIn("<h2>Baking something else?</h2>", en)
        self.assertIn('<span class="bk-eyebrow">Flour finder</span>', en)
        self.assertIn('lang="nl">Wit brood</a>', en)
        self.assertIn('aria-label="Breadcrumb"', en)
        nl = self.html("/winkel/bloemkiezer/pizza/", "nl")
        self.assertIn('"winkel-titel">Welke bloem voor pizza?</h1>', nl)
        self.assertIn("<h2>Iets anders bakken?</h2>", nl)
        self.assertNotIn(NL_LANG + ">", nl.split("<body", 1)[1])

    def test_overzicht_titel_vertaald_intro_en_kennislinks_nl(self) -> None:
        """46T025: titel in de paginataal; intro (wij-zin) en kennislinks NL."""
        fr = self.html("/winkel/bloemkiezer/", "fr")
        self.assertIn(">De quelle farine avez-vous besoin ?</h1>", fr)
        self.assertIn('<p class="kennis__intro" lang="nl">Zeg wat je wilt bakken.', fr)
        self.assertIn('<p lang="nl"><a href="/winkel/kennis/bloemtypen/">', fr)
        self.assertIn(">Welke bloem heb je nodig?</h1>", self.html("/winkel/bloemkiezer/", "nl"))
