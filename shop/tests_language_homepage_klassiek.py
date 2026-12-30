"""Klassieke homepage (zonder websitethema) in vier talen (tekstbatch 44T001)."""

from __future__ import annotations

import re
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from branding.models import BrandKit
from core.test_base import TwoTenantTestCase
from orders.models import PickupLocation
from products.models import Product, ProductPrice

EXPECTED = {
    "nl": (
        "Bekijk ons assortiment",
        "Onze favorieten",
        ">per stuk<",
        "Bekijk het volledige assortiment &rarr;",
        ">Locaties<",
        ">Bestel direct<",
        ">Winkel<",
        ">Online bestellen &amp; afhalen<",
        'aria-label="Chat via WhatsApp"',
        "Stel je vraag via WhatsApp",
    ),
    "en": (
        "View our range",
        "Our favourites",
        ">each<",
        "View the full range &rarr;",
        ">Locations<",
        ">Order now<",
        ">Shop<",
        ">Order online &amp; collect<",
        'aria-label="Chat on WhatsApp"',
        "Ask your question on WhatsApp",
    ),
    "de": (
        "Unser Sortiment ansehen",
        "Unsere Favoriten",
        ">pro Stück<",
        "Das ganze Sortiment ansehen &rarr;",
        ">Laden<",
        ">Jetzt bestellen<",
        ">Online bestellen &amp; abholen<",
        'aria-label="Per WhatsApp chatten"',
        "Stell deine Frage per WhatsApp",
    ),
    "fr": (
        "Voir notre assortiment",
        "Nos favoris",
        ">la pièce<",
        "Voir tout l’assortiment &rarr;",
        ">Boutique<",
        ">Commander maintenant<",
        ">Commander en ligne et retirer<",
        'aria-label="Discuter sur WhatsApp"',
        "Posez votre question sur WhatsApp",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class ClassicHomepageLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.website_theme_enabled = False
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.delivery_area_text = "Bezorging in Zwolle"
        self.tenant.save()
        brandkit = BrandKit.load(self.tenant)
        brandkit.whatsapp_number = "31600000000"
        brandkit.save()
        cache.clear()
        product = Product.objects.create(
            tenant=self.tenant,
            name="Pain aux céréales",
            is_active=True,
            is_featured=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("4.50"), is_available=True
        )
        PickupLocation.objects.create(
            tenant=self.tenant, name="De <Winkel>", type="shop", is_active=True
        )

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_classic_homepage_follows_language(self) -> None:
        for language, texts in EXPECTED.items():
            with self.subTest(language=language):
                html = self.html(language)
                for text in texts:
                    self.assertIn(text, html)
                self.assertIn("Pain aux céréales", html)
                self.assertNotIn("De <Winkel>", html)

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("fr")
        self.assertIn("Bekijk ons assortiment", html)
        self.assertNotIn("Voir notre assortiment", html)
