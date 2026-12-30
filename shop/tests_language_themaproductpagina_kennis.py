"""Themaproductpagina (kennisdeel) in de paginataal (COMMIT_46T018).

Koppen van gebruik, herkomst, bewaren, ingrediënten en "Uit hetzelfde schap" volgen de taal;
de T-typentabel blijft buiten deze batch (open vraag) en de productnaam letterlijk.
"""

from __future__ import annotations

import re
from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.template import Context, Template
from django.utils import translation

from products.models import Product, ProductPrice
from products.services.kennis import zet_kenmerken, zet_vragen
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis

VERWACHT = {
    "nl": (
        "<h2>Waar je het voor gebruikt</h2>",
        "<h2>Waarom wij dit gebruiken</h2>",
        "<strong>Tip van de bakker</strong>",
        '<h2 id="boer-kop">Waar het vandaan komt</h2>',
        "<h2>Bewaren en vragen</h2>",
        "<summary>Kenmerken</summary>",
        "<summary>Ingrediënten en allergenen</summary>",
        "<dt>Ingrediënten</dt>",
        "<dt>Landbouw</dt>",
        '<h2 id="verwant-kop">Uit hetzelfde schap</h2>',
    ),
    "en": (
        "<h2>What it is for</h2>",
        "<h2>Why we use it</h2>",
        "<strong>Baker’s tip</strong>",
        '<h2 id="boer-kop">Where it comes from</h2>',
        "<h2>Storage and questions</h2>",
        "<summary>Features</summary>",
        "<summary>Ingredients and allergens</summary>",
        "<dt>Ingredients</dt>",
        "<dt>Agriculture</dt>",
        '<h2 id="verwant-kop">From the same shelf</h2>',
    ),
    "de": (
        "<h2>Wofür du es verwendest</h2>",
        '<h2 id="boer-kop">Woher es kommt</h2>',
        "<summary>Zutaten und Allergene</summary>",
        '<h2 id="verwant-kop">Aus demselben Regal</h2>',
    ),
    "fr": (
        "<h2>À quoi il sert</h2>",
        "<h2>Conservation et questions</h2>",
        "<summary>Caractéristiques</summary>",
        '<h2 id="verwant-kop">Du même rayon</h2>',
    ),
}


class ThemaproductpaginaKennisLanguageTests(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        # De thema-weergave is vertaald; het webshopjasje op het bestel-domein (ADR-0016, via
        # feature) nog niet. Deze tests bewaken de thema-weergave.
        thema = patch("shop.views.winkel.in_webshopjasje", return_value=False)
        thema.start()
        self.addCleanup(thema.stop)
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.lennox.waarom_de_bakker = "Omdat hij goed rijst."
        self.lennox.tip = "Laat het deeg rusten."
        self.lennox.ingredients_text = "Tarwe"
        self.lennox.save()
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        zet_vragen(self.lennox, [{"vraag": "Hoe bewaar ik bloem?", "antwoord": "Koel."}])
        rogge = Product.objects.create(
            tenant=self.tenant, name="Roggemeel", is_active=True, vat_category=self.laag
        )
        rogge.categories.add(self.meel)
        ProductPrice.objects.create(product=rogge, category=self.retail, price=Decimal("3.21"))
        cache.clear()

    def html(self, language: str) -> str:
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = self.client.get(self.url, HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_koppen_volgen_de_taal_en_namen_blijven(self) -> None:
        for language, teksten in VERWACHT.items():
            with self.subTest(language=language):
                html = self.html(language)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                self.assertIn("<h1>Tarwebloem Lennox van Landgoud</h1>", html)
                self.assertIn("Roggemeel", html)

    def test_teksten_zonder_vaste_proefdata(self) -> None:
        bron = (
            '{% load i18n %}{% translate "Ook te koop bij" %}|{% translate "Op tafel bij" %}|'
            '{% translate "Hiermee bakken wij" %}|'
            "{% blocktranslate with maker=m %}Foto: {{ maker }}{% endblocktranslate %}"
        )
        verwacht = {
            "nl": "Ook te koop bij|Op tafel bij|Hiermee bakken wij|Foto: Anna",
            "en": "Also for sale at|On the table at|What we bake with it|Photo: Anna",
            "de": "Auch erhältlich bei|Auf dem Tisch bei|Damit backen wir|Foto: Anna",
            "fr": "Également en vente chez|À table chez|Ce que nous en faisons|Photo : Anna",
        }
        for taal, tekst in verwacht.items():
            with translation.override(taal):
                self.assertEqual(Template(bron).render(Context({"m": "Anna"})), tekst)
