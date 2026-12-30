"""Productkaart in vier talen (tekstbatch 46T004)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

KAART = {
    "nl": (
        'card-badge-soldout">Uitverkocht<',
        ">Nieuw<",
        "'stock' ? 'Beperkte voorraad' : product.badge_type === 'soldout' ? 'Uitverkocht' : ''",
        ">Personaliseer<",
        "x-cloak>pdf om te printen<",
        "x-cloak>excl. BTW<",
        'card-avail-badge-label">Bestelbaar op<',
        "disabled>Niet beschikbaar<",
        ">Bekijken<",
        ">Kies<",
        ">In mandje<",
    ),
    "en": (
        'card-badge-soldout">Sold out<',
        ">New<",
        "'stock' ? 'Limited stock' : product.badge_type === 'soldout' ? 'Sold out' : ''",
        ">Personalise<",
        "x-cloak>printable PDF<",
        "x-cloak>excl. VAT<",
        'card-avail-badge-label">Available on<',
        "disabled>Not available<",
        ">View<",
        ">Choose<",
        ">Add to basket<",
    ),
    "de": (
        'card-badge-soldout">Ausverkauft<',
        ">Neu<",
        "'stock' ? 'Begrenzter Vorrat' : product.badge_type === 'soldout' ? 'Ausverkauft' : ''",
        ">Personalisieren<",
        "x-cloak>PDF zum Ausdrucken<",
        "x-cloak>zzgl. MwSt.<",
        'card-avail-badge-label">Bestellbar am<',
        "disabled>Nicht verfügbar<",
        ">Ansehen<",
        ">Wählen<",
        ">In den Warenkorb<",
    ),
    "fr": (
        'card-badge-soldout">Épuisé<',
        ">Nouveau<",
        "'stock' ? 'Stock limité' : product.badge_type === 'soldout' ? 'Épuisé' : ''",
        ">Personnaliser<",
        "x-cloak>PDF à imprimer<",
        "x-cloak>HT<",
        'card-avail-badge-label">Disponible le<',
        "disabled>Indisponible<",
        ">Voir<",
        ">Choisir<",
        ">Au panier<",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class ProductkaartLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.webshop_dag_vooraf = False
        self.tenant.website_theme_enabled = False
        self.tenant.save()
        cache.clear()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_card_follows_language_in_both_views(self) -> None:
        for weergave in ("raster", "rijen"):
            self.tenant.winkel_weergave = weergave
            self.tenant.save()
            cache.clear()
            for language, texts in KAART.items():
                with self.subTest(weergave=weergave, language=language):
                    html = self.html(language)
                    for text in texts:
                        self.assertIn(text, html)

    def test_own_sold_out_text_stays_literal_and_escaped(self) -> None:
        self.tenant.tekst_even_op = "Even op, 'komt' terug"
        self.tenant.save()
        cache.clear()
        html = self.html("en")
        self.assertIn('card-badge-soldout">Even op, &#x27;komt&#x27; terug<', html)
        self.assertIn("Even op, \\u0027komt\\u0027 terug", html)
        self.assertNotIn('card-badge-soldout">Sold out<', html)
        self.assertIn(">Add to basket<", html)
