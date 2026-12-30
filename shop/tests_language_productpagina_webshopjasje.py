"""Productpagina in het webshopjasje in de paginataal (COMMIT_46T021).

Zelfde vaste teksten als de themaproductpagina (46T017); productnaam en bioregel blijven
letterlijk; bedragen in de notatie van de paginataal (46C002). NL woordelijk gelijk, op het
enkelvoud van de beoordelingen na.
"""

from __future__ import annotations

import re
from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache

from products.models import Product, ProductPrice
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis

VERWACHT = {
    "nl": (
        'aria-label="Kruimelpad"',
        ">Winkel</a>",
        ">Kies je zak</legend>",
        'data-perkg="€ 2,65 per kg"',
        "<span data-winkel-prijs>€ 13,25</span>",
        ">In het mandje</a>",
        "Per post bezorgd, of je neemt het mee als je je brood ophaalt.",
        "Geschreven door Jan, De Korenschoof.",
        ">Categorie</span>",
        'placeholder="Zoek in de winkel…"',
    ),
    "en": (
        'aria-label="Breadcrumb"',
        ">Shop</a>",
        ">Choose your bag</legend>",
        'data-perkg="€2.65 per kg"',
        "<span data-winkel-prijs>€13.25</span>",
        ">Add to basket</a>",
        "Delivered by post, or you take it with you when you collect your bread.",
        "Written by Jan, De Korenschoof.",
        ">Category</span>",
        'placeholder="Search the shop…"',
    ),
    "de": (
        ">Wähle deine Tüte</legend>",
        "Per Post geliefert, oder du nimmst es mit, wenn du dein Brot abholst.",
        ">Kategorie</span>",
    ),
    "fr": (
        ">Choisissez votre sachet</legend>",
        "Livré par la poste, ou vous l’emportez en venant chercher votre pain.",
    ),
}


class ProductpaginaWebshopjasjeTalenTests(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        jasje = patch("shop.views.winkel.in_webshopjasje", return_value=True)
        jasje.start()
        self.addCleanup(jasje.stop)
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.winkelpaginas_auteur = "Jan"
        self.tenant.save()
        cache.clear()

    def html(self, taal: str, url: str | None = None, **params: str) -> str:
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = self.client.get(url or self.url, params, HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "webshop/winkel/product.html")
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_vaste_teksten_in_vier_talen_naam_blijft(self) -> None:
        for taal, teksten in VERWACHT.items():
            html = self.html(taal, gewicht="5kg")
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)
            self.assertIn("<h1>Tarwebloem Lennox van Landgoud</h1>", html)

    def test_kaart_in_hetzelfde_schap(self) -> None:
        rogge = Product.objects.create(
            tenant=self.tenant, name="Roggemeel", is_active=True, vat_category=self.laag
        )
        rogge.categories.add(self.meel)
        ProductPrice.objects.create(
            product=rogge, category=self.retail, price=Decimal("2.293578"), is_available=True
        )
        verwacht = {
            "nl": ("Vanaf € 3,75", ">Kies</span>", "€ 2,50", ">Bekijk</span>"),
            "en": ("From €3.75", ">Choose</span>", "€2.50", ">View</span>"),
            "de": ("Ab 3,75 €", ">Wählen</span>", ">Ansehen</span>", ">Aus demselben Regal<"),
            "fr": ("À partir de 3,75 €", ">Choisir</span>", ">Voir</span>"),
        }
        for taal, teksten in verwacht.items():
            # Op Roggemeel staat de kaart van Lennox (twee zakken), op Lennox die van Roggemeel.
            html = self.html(taal, f"/winkel/{rogge.slug}/") + self.html(taal)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html.replace("\u00a0", " "))
