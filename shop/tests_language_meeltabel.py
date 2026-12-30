"""T-typentabel op de themaproductpagina in de paginataal (COMMIT_46T019).

Kop, uitleg, kolomkoppen en omschrijvingen volgen de taal; typenamen (T55, Type 550, 0)
blijven letterlijk. De kennispagina blijft NL (eigen inhoud, besluit 2a), ook de links ernaar.
"""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache

from products.services.kennis import zet_kenmerken
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis

VERWACHT = {
    "nl": ("<h2>Vergelijkbaar met</h2>", '<th scope="col">Duitsland</th>', "witte broodbloem"),
    "en": ("<h2>Comparable to</h2>", '<th scope="col">Germany</th>', "white bread flour"),
    "de": ("<h2>Vergleichbar mit</h2>", '<th scope="col">Deutschland</th>', "weißes Brotmehl"),
    "fr": ("<h2>Comparable à</h2>", '<th scope="col">Allemagne</th>', "farine blanche à pain"),
}


class MeeltabelLanguageTests(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        cache.clear()

    def html(self, path: str, language: str) -> str:
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = self.client.get(path, HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_tabel_volgt_de_taal_en_typenamen_blijven(self) -> None:
        for language, teksten in VERWACHT.items():
            with self.subTest(language=language):
                html = self.html(self.url, language)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                self.assertIn('<tr class="dit"><td>T55</td><td>Type 550</td><td>0</td>', html)
                andere = [t[2] for taal, t in VERWACHT.items() if taal != language]
                for tekst in andere:
                    self.assertNotIn(tekst, html)

    def test_kennislinks_en_kennispagina_blijven_nederlands(self) -> None:
        html = self.html(self.url, "en")
        self.assertIn('<p lang="nl"><a href="/winkel/kennis/bloemtypen/">Alle bloemtypen', html)
        self.assertEqual(html.count('<p lang="nl"><a href="/winkel/'), 3)
        self.assertNotIn('<p lang="nl"><a', self.html(self.url, "nl"))
        kennis = self.html("/winkel/kennis/bloemtypen/", "en")
        self.assertIn("witte broodbloem", kennis)
        self.assertNotIn("white bread flour", kennis)
