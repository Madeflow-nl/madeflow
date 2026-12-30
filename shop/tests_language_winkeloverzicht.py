"""Winkeloverzicht en categoriepagina in het webshopjasje in de paginataal (COMMIT_46T026).

Kruimelpad, schuifrijknoppen als hele zinnen (kort en lang, nooit een aangeplakt "in ..."),
aantal producten met meervoud en paginering. Categorie- en productnamen blijven letterlijk.
NL woordelijk gelijk.
"""

from __future__ import annotations

import re
from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache

from products.models import Product, ProductPrice
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis

JASJE = {
    "nl": (
        '<h1 class="wp-verborgen">Winkel</h1>',
        '<span class="winkel-rij__naar-kort">Bekijk alle 5 producten</span>',
        '<span class="winkel-rij__naar-cat">Bekijk alle 5 producten in Meel &amp; bloem</span>',
        'aria-label="Terug naar vorige producten"',
        "<span>Bekijk alle 5</span>",
    ),
    "en": (
        '<h1 class="wp-verborgen">Shop</h1>',
        '<span class="winkel-rij__naar-kort">View all 5 products</span>',
        '<span class="winkel-rij__naar-cat">View all 5 products in Meel &amp; bloem</span>',
        'aria-label="More products"',
        "<span>View all 5</span>",
    ),
    "de": (
        '<span class="winkel-rij__naar-cat">Alle 5 Produkte in Meel &amp; bloem ansehen</span>',
        "<span>Alle 5 ansehen</span>",
    ),
    "fr": ('<span class="winkel-rij__naar-kort">Voir les 5 produits</span>',),
}

CATEGORIE = {
    "nl": (
        'aria-label="Kruimelpad"',
        "Alle producten</a>",
        "5 producten</span>",
        'aria-label="Pagina\'s"',
        ">Volgende</a>",
        "<span>Pagina 1 van 3</span>",
    ),
    "en": (
        'aria-label="Breadcrumb"',
        "All products</a>",
        "5 products</span>",
        'aria-label="Pages"',
        ">Next</a>",
        "<span>Page 1 of 3</span>",
    ),
    "de": ("5 Produkte</span>", 'aria-label="Seiten"', ">Weiter</a>", "<span>Seite 1 von 3</span>"),
    "fr": ("5 produits</span>", ">Suivante</a>", "<span>Page 1 sur 3</span>"),
}


def _plat(html: str) -> str:
    html = " ".join(html.split()).replace(" ", " ")
    return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))


class WinkeloverzichtTalenTests(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        for i in range(4):
            product = Product.objects.create(
                tenant=self.tenant, name=f"Meel {i}", is_active=True, vat_category=self.laag
            )
            product.categories.add(self.meel)
            ProductPrice.objects.create(
                product=product, category=self.retail, price=Decimal("2.293578"), is_available=True
            )
        cache.clear()

    def html(self, taal: str, url: str, **params: str) -> str:
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = self.client.get(url, params, HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 200)
        return _plat(response.content.decode())

    def controleer(self, verwacht: dict[str, tuple[str, ...]], url: str, **params: str) -> None:
        for taal, teksten in verwacht.items():
            html = self.html(taal, url, **params)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)

    def test_webshopjasje_overzicht(self) -> None:
        with patch("shop.views.winkel.in_webshopjasje", return_value=True):
            self.controleer(JASJE, "/winkel/")

    def test_webshopjasje_categorie_met_paginas(self) -> None:
        with (
            patch("shop.views.winkel.in_webshopjasje", return_value=True),
            patch("shop.services.winkeloverzicht.PER_PAGINA", 2),
        ):
            self.controleer(CATEGORIE, f"/winkel/{self.meel.slug}/")
            html = self.html("en", f"/winkel/{self.meel.slug}/", pagina="2")
            self.assertIn(">Previous</a>", html)
