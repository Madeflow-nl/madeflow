"""Themahomepage in vier talen (tekstbatch 44T002)."""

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
from shop.models import FaqItem

EXPECTED = {
    "nl": (
        ">Naar het assortiment<",
        ">Uit de bakkerij<",
        "<h2>Over ons</h2>",
        ">Uit de webshop<",
        "<h2>Onze favorieten</h2>",
        ">per stuk<",
        ">Bekijk het hele assortiment<",
        ">Langskomen<",
        "<h2>Waar je ons vindt</h2>",
        ">Goed om te weten<",
        "<h2>Veelgestelde vragen</h2>",
        "<h2>Vers op tafel?</h2>",
        "<p>Bestel online, dan staat het voor je klaar.</p>",
        ">Naar de webshop<",
    ),
    "en": (
        ">To our range<",
        ">From the bakery<",
        "<h2>About us</h2>",
        ">From the webshop<",
        "<h2>Our favourites</h2>",
        ">each<",
        ">View the whole range<",
        ">Drop by<",
        "<h2>Where to find us</h2>",
        ">Good to know<",
        "<h2>Frequently asked questions</h2>",
        "<h2>Fresh on the table?</h2>",
        "<p>Order online and it will be ready for you.</p>",
        ">To the webshop<",
    ),
    "de": (
        ">Zum Sortiment<",
        ">Aus der Backstube<",
        ">Aus dem Webshop<",
        ">Vorbeikommen<",
        "<h2>Wo du uns findest</h2>",
        ">Gut zu wissen<",
        "<h2>Häufige Fragen</h2>",
        "<h2>Frisch auf den Tisch?</h2>",
        "dann liegt es für dich bereit.",
        ">Zum Webshop<",
    ),
    "fr": (
        ">Voir l’assortiment<",
        ">De la boulangerie<",
        ">De la boutique en ligne<",
        ">Passez nous voir<",
        "<h2>Où nous trouver</h2>",
        ">Bon à savoir<",
        "<h2>Questions fréquentes</h2>",
        "Du frais sur la table",
        "tout sera prêt pour vous.",
        ">Vers la boutique en ligne<",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class ThemeHomepageLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.website_theme_enabled = True
        self.tenant.show_faq = True
        self.tenant.save()
        brandkit = BrandKit.load(self.tenant)
        brandkit.about_heading = ""
        brandkit.about_text = "Wij bakken elke nacht."
        brandkit.save()
        cache.clear()
        FaqItem.objects.filter(tenant=self.tenant).delete()
        FaqItem.objects.create(tenant=self.tenant, question="Kan ik afhalen?", answer="Ja.")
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

    def test_theme_homepage_follows_language(self) -> None:
        for language, texts in EXPECTED.items():
            with self.subTest(language=language):
                html = self.html(language)
                for text in texts:
                    self.assertIn(text, html)
                self.assertIn("Pain aux céréales", html)
                self.assertNotIn("De <Winkel>", html)
                if language != "nl":
                    self.assertNotIn("Waar je ons vindt", html)

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("en")
        self.assertIn("<h2>Waar je ons vindt</h2>", html)
        self.assertNotIn("Where to find us", html)
