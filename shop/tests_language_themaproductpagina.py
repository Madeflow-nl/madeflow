"""Themaproductpagina (koopdeel) in de paginataal (COMMIT_46T017).

Vaste teksten volgen de taal; de productnaam blijft letterlijk; de prijs volgt de notatie van
de paginataal (46C002); NL blijft woordelijk gelijk, op het enkelvoud van de beoordelingen na.
"""

from __future__ import annotations

import re
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache

from shop.tests_winkelpagina import HOST, WinkelpaginaBasis

VERWACHT = {
    "nl": (
        'aria-label="Kruimelpad"',
        ">Winkel</a>",
        "<legend>Kies je zak</legend>",
        "€ 2,65 per kg",
        "data-winkel-knop>In het mandje</a>",
        "Wij versturen per post, of je neemt het mee als je je brood ophaalt.",
        "Geschreven door Jan, De Korenschoof.",
        "<h2>Over dit product</h2>",
    ),
    "en": (
        'aria-label="Breadcrumb"',
        ">Shop</a>",
        "<legend>Choose your bag</legend>",
        "€2.65 per kg",
        "data-winkel-knop>Add to basket</a>",
        "We send it by post, or you take it with you when you collect your bread.",
        "Written by Jan, De Korenschoof.",
        "<h2>About this product</h2>",
    ),
    "de": (
        ">Shop</a>",
        "<legend>Wähle deine Tüte</legend>",
        "2,65 € pro kg",  # witruimte genormaliseerd, ook de harde spatie
        "data-winkel-knop>In den Warenkorb</a>",
        "Geschrieben von Jan, De Korenschoof.",
    ),
    "fr": (
        ">Boutique</a>",
        "<legend>Choisissez votre sachet</legend>",
        "2,65 € le kg",
        "data-winkel-knop>Ajouter au panier</a>",
        "<h2>À propos de ce produit</h2>",
    ),
}


class ThemaproductpaginaLanguageTests(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        # De thema-weergave is vertaald; het webshopjasje op het bestel-domein (ADR-0016, via
        # feature) nog niet. Deze tests bewaken de thema-weergave.
        thema = patch("shop.views.winkel.in_webshopjasje", return_value=False)
        thema.start()
        self.addCleanup(thema.stop)
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.winkelpaginas_auteur = "Jan"
        self.tenant.save()
        self.lennox.description = "Gemalen op steen."
        self.lennox.save()
        cache.clear()

    def html(self, language: str) -> str:
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = self.client.get(self.url, {"gewicht": "5kg"}, HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_vaste_teksten_volgen_de_taal_en_naam_blijft(self) -> None:
        for language, teksten in VERWACHT.items():
            with self.subTest(language=language):
                html = self.html(language)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                self.assertIn("<h1>Tarwebloem Lennox van Landgoud</h1>", html)

    def test_niet_leverbaar_en_meervoud(self) -> None:
        from django.template import Context, Template
        from django.utils import translation

        bron = (
            "{% load i18n %}{% blocktranslate trimmed count aantal=n with gemiddelde=g %}"
            "{{ gemiddelde }} · {{ aantal }} beoordeling van een klant{% plural %}"
            "{{ gemiddelde }} · {{ aantal }} beoordelingen van klanten{% endblocktranslate %}"
        )
        uitkomst = {}
        for taal in ("nl", "en", "fr"):
            with translation.override(taal):
                uitkomst[taal] = [
                    Template(bron).render(Context({"n": n, "g": "4,8"})) for n in (1, 2)
                ]
        self.assertEqual(
            uitkomst["nl"],
            ["4,8 · 1 beoordeling van een klant", "4,8 · 2 beoordelingen van klanten"],
        )
        self.assertEqual(uitkomst["en"][1], "4,8 · 2 customer reviews")
        self.assertEqual(uitkomst["fr"], ["4,8 · 1 avis client", "4,8 · 2 avis clients"])
        with translation.override("de"):
            nu = Template('{% load i18n %}{% translate "Nu niet leverbaar" %}').render(Context())
        self.assertEqual(nu, "Derzeit nicht lieferbar")
