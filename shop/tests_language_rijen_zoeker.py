"""Rijen-zoeker en rijen van de winkelweergave in vier talen (tekstbatches 46T011 t/m 46T013)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from branding.models import BrandKit
from core.test_base import TwoTenantTestCase

# Vaste teksten zoals ze in de HTML staan; zinnen voor Alpine zitten escapejs'ed in de expressie.
ZOEKER = {
    "nl": (
        'for="winkel-zoekveld">Zoek in de winkel</label>',
        'placeholder="Zoek in de winkel…"',
        'aria-label="Zoekopdracht wissen"',
        'aria-label="Suggesties"',
        "Bedoel je %(woord)s?",
        'aria-hidden="true">Categorieën</div>',
        'aria-hidden="true">Producten</div>',
        "Geen product gevonden voor “%(zoekterm)s”",
        "Misschien heb je hier iets aan:",
        "<span>Niet gevonden wat je zoekt? Stuur ons een berichtje</span>",
        "Hoi, ik zocht in de webshop naar “%(zoekterm)s” maar vond het niet.",
    ),
    "en": (
        'for="winkel-zoekveld">Search the shop</label>',
        'placeholder="Search the shop…"',
        'aria-label="Clear search"',
        'aria-label="Suggestions"',
        "Did you mean %(woord)s?",
        'aria-hidden="true">Categories</div>',
        'aria-hidden="true">Products</div>',
        "No product found for “%(zoekterm)s”",
        "Perhaps one of these helps:",
        "<span>Can't find what you're looking for? Send us a message</span>",
        "Hi, I searched the webshop for “%(zoekterm)s” but couldn\\u0027t find it.",
    ),
    "de": (
        'for="winkel-zoekveld">Im Shop suchen</label>',
        'aria-label="Suche löschen"',
        "Meintest du %(woord)s?",
        'aria-hidden="true">Kategorien</div>',
        'aria-hidden="true">Produkte</div>',
        "Vielleicht hilft dir das:",
        "<span>Nicht gefunden, was du suchst? Schick uns eine Nachricht</span>",
    ),
    "fr": (
        'for="winkel-zoekveld">Rechercher dans la boutique</label>',
        'aria-label="Effacer la recherche"',
        "Vouliez\\u002Dvous dire %(woord)s\u00a0?",
        'aria-hidden="true">Catégories</div>',
        'aria-hidden="true">Produits</div>',
        "Aucun produit trouvé pour «\u00a0%(zoekterm)s\u00a0»",
        "Ceci pourrait vous aider\u00a0:",
    ),
}

RIJEN = {
    "nl": (
        'aria-label="Terug naar vorige producten"',
        'aria-label="Meer producten"',
        'aria-label="Kruimelpad"',
        "</span> Alle producten",
        "&times; Wis zoekopdracht",
        "zoekResultaat ? 'Zoeken' : huidigeCategorie()",
        "Resultaten voor “%(zoekterm)s”",
    ),
    "en": (
        'aria-label="Back to previous products"',
        'aria-label="More products"',
        'aria-label="Breadcrumb"',
        "</span> All products",
        "&times; Clear search",
        "zoekResultaat ? 'Search' : huidigeCategorie()",
        "Results for “%(zoekterm)s”",
    ),
    "de": (
        'aria-label="Zurück zu den vorherigen Produkten"',
        "</span> Alle Produkte",
        "&times; Suche löschen",
        "Ergebnisse für „%(zoekterm)s“",
    ),
    "fr": (
        'aria-label="Revenir aux produits précédents"',
        "</span> Tous les produits",
        "Résultats pour «\u00a0%(zoekterm)s\u00a0»",
    ),
}

VAK_EN_TIP = {
    "nl": (
        '<span class="winkel-vak__label">Categorie</span>',
        'aria-label="Kies een categorie"',
        "<span>Kies een categorie</span>",
        "tab.is_alles ? 'Alle producten' : tab.name",
        'aria-label="Tip van de bakker tonen of verbergen"',
        'aria-label="Tip inklappen"',
        '<span class="winkel-tip__kop"> Tip van de bakker </span>',
        "Herkomst: %(herkomst)s",
    ),
    "en": (
        '<span class="winkel-vak__label">Category</span>',
        'aria-label="Choose a category"',
        "tab.is_alles ? 'All products' : tab.name",
        'aria-label="Show or hide the baker’s tip"',
        'aria-label="Collapse tip"',
        '<span class="winkel-tip__kop"> Baker’s tip </span>',
        "Origin: %(herkomst)s",
    ),
    "de": (
        '<span class="winkel-vak__label">Kategorie</span>',
        "<span>Kategorie wählen</span>",
        '<span class="winkel-tip__kop"> Tipp vom Bäcker </span>',
        "Herkunft: %(herkomst)s",
    ),
    "fr": (
        '<span class="winkel-vak__label">Catégorie</span>',
        '<span class="winkel-tip__kop"> Le conseil du boulanger </span>',
        "Origine\u00a0: %(herkomst)s",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class RijenZoekerLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.webshop_dag_vooraf = False
        self.tenant.website_theme_enabled = False
        self.tenant.winkel_weergave = "rijen"
        self.tenant.save()
        brandkit = BrandKit.load(self.tenant)
        brandkit.whatsapp_number = "31612345678"
        brandkit.save()
        cache.clear()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        # Alleen gewone witruimte samenvoegen; de Franse niet-afbreekbare spatie blijft staan.
        return re.sub(r"[ \t\r\n]+", " ", response.content.decode())

    def test_search_box_follows_language(self) -> None:
        for language, texts in ZOEKER.items():
            with self.subTest(language=language):
                html = self.html(language)
                for text in texts:
                    self.assertIn(text, html)
                # De meervoudzin komt uit de JS; de zoekterm wordt nooit aan zinsdelen geplakt.
                self.assertIn('x-text="toonAllesTekst()"', html)
                self.assertNotIn("Toon alle &#x27; +", html)

    def test_rows_and_breadcrumb_follow_language(self) -> None:
        for language, texts in RIJEN.items():
            with self.subTest(language=language):
                html = self.html(language)
                for text in texts:
                    self.assertIn(text, html)
                # "Bekijk alle ..." komt als hele zin uit de JS, kort en lang apart.
                self.assertIn("WinkelRijen.bekijkAlle(rij.products.length, rij.name).lang", html)
                self.assertNotIn("&#x27; in &#x27; + rij.name", html)

    def test_category_box_and_tip_follow_language(self) -> None:
        brandkit = BrandKit.load(self.tenant)
        brandkit.tip_aan = True
        brandkit.save()
        cache.clear()
        for language, texts in VAK_EN_TIP.items():
            with self.subTest(language=language):
                html = self.html(language)
                for text in texts:
                    self.assertIn(text, html)
        # Een eigen kop van de bakker blijft letterlijk, ook in een andere taal.
        brandkit.tip_kop = "Jan zegt"
        brandkit.save()
        cache.clear()
        self.assertIn('<span class="winkel-tip__kop"> Jan zegt </span>', self.html("en"))

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("en")
        self.assertIn('placeholder="Zoek in de winkel…"', html)
        self.assertNotIn("Search the shop", html)
