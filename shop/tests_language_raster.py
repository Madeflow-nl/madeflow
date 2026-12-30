"""Productenpagina in rasterweergave in vier talen (tekstbatch 46T001)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

RASTER = {
    "nl": (
        "| Assortiment</title>",
        "<p>Producten laden...</p>",
        "<p>Geen producten gevonden.</p>",
        'aria-label="Productcategorieën"',
        'aria-label="Zoeken"',
        'placeholder="Zoek een product..."',
        'aria-label="Zoeken sluiten"',
        ">Geen producten gevonden<",
    ),
    "en": (
        "| Products</title>",
        "<p>Loading products...</p>",
        "<p>No products found.</p>",
        'aria-label="Product categories"',
        'aria-label="Search"',
        'placeholder="Search for a product..."',
        'aria-label="Close search"',
        ">No products found<",
    ),
    "de": (
        "<p>Produkte werden geladen...</p>",
        "<p>Keine Produkte gefunden.</p>",
        'aria-label="Produktkategorien"',
        'aria-label="Suchen"',
        'placeholder="Produkt suchen..."',
        'aria-label="Suche schließen"',
        ">Keine Produkte gefunden<",
    ),
    "fr": (
        "<p>Chargement des produits...</p>",
        "<p>Aucun produit trouvé.</p>",
        'aria-label="Catégories de produits"',
        'aria-label="Rechercher"',
        'placeholder="Rechercher un produit..."',
        'aria-label="Fermer la recherche"',
        ">Aucun produit trouvé<",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class RasterLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.winkel_weergave = "raster"
        self.tenant.webshop_dag_vooraf = False
        self.tenant.save()
        cache.clear()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_raster_page_follows_language(self) -> None:
        for language, texts in RASTER.items():
            with self.subTest(language=language):
                html = self.html(language)
                for text in texts:
                    self.assertIn(text, html)

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("en")
        self.assertIn('placeholder="Zoek een product..."', html)
        self.assertNotIn("Search for a product", html)
