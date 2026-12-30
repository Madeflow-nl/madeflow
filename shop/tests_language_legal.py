"""Juridische pagina's en Over ons in vier talen (tekstbatch 44T006)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from branding.models import BrandKit
from core.test_base import TwoTenantTestCase

LINK = (
    '<a href="https://www.cloudflare.com/turnstile-privacy-policy/" target="_blank" '
    'rel="noopener noreferrer">Cloudflare Turnstile Privacy Addendum</a>.'
)
JURIDISCH = {
    "nl": (
        '<h1 class="legal-title">Privacyverklaring</h1>',
        "<h2>Bot-bescherming</h2>",
        "Om onze formulieren te beschermen tegen misbruik gebruiken wij Cloudflare Turnstile.",
        "leest u in het" + LINK,
        "&larr; Terug naar de winkel",
    ),
    "en": (
        '<h1 class="legal-title">Privacy statement</h1>',
        "<h2>Bot protection</h2>",
        "To protect our forms against misuse, we use Cloudflare Turnstile.",
        "about this in the" + LINK,
        "&larr; Back to the shop",
    ),
    "de": (
        '<h1 class="legal-title">Datenschutzerklärung</h1>',
        "<h2>Bot-Schutz</h2>",
        "Um unsere Formulare vor Missbrauch zu schützen, verwenden wir Cloudflare Turnstile.",
        "lesen Sie im" + LINK,
        "&larr; Zurück zum Shop",
    ),
    "fr": (
        '<h1 class="legal-title">Déclaration de confidentialité</h1>',
        "<h2>Protection contre les robots</h2>",
        "Pour protéger nos formulaires contre les abus, nous utilisons Cloudflare Turnstile.",
        "consultez le" + LINK,
        "&larr; Retour à la boutique",
    ),
}
TITELS = {
    "en": ("Terms and conditions", "Cookie policy"),
    "de": ("Allgemeine Geschäftsbedingungen", "Cookie-Richtlinie"),
    "fr": ("Conditions générales", "Politique en matière de cookies"),
}
OVER_ONS = {
    "nl": (
        '<h1 class="about-title">Over ons</h1>',
        'alt="Over De &lt;Bakker&gt;"',
        "<h2>Contact</h2>",
    ),
    "en": ('<h1 class="about-title">About us</h1>', 'alt="About De &lt;Bakker&gt;"'),
    "de": ('alt="Über De &lt;Bakker&gt;"', "&larr; Zurück zum Shop"),
    "fr": ('alt="À propos de De &lt;Bakker&gt;"', "&larr; Retour à la boutique"),
}


@override_settings(ALLOWED_HOSTS=["*"], TURNSTILE_SITE_KEY="test-key")
class LegalAndAboutLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.name = "De <Bakker>"
        self.tenant.save()
        brandkit = BrandKit.load(self.tenant)
        brandkit.about_text = "Wij bakken."
        brandkit.about_image = "branding/over.jpg"
        brandkit.save()
        cache.clear()

    def html(self, path: str, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(path, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_privacy_page_follows_language(self) -> None:
        for language, texts in JURIDISCH.items():
            with self.subTest(language=language):
                html = self.html("/privacy/", language)
                for text in texts:
                    self.assertIn(text, html)
                if language != "nl":
                    self.assertIn('<div class="legal-content" lang="nl">', html)

    def test_default_titles_of_terms_and_cookies_follow_language(self) -> None:
        for language, (terms, cookies) in TITELS.items():
            with self.subTest(language=language):
                self.assertIn(
                    f'<h1 class="legal-title">{terms}</h1>', self.html("/voorwaarden/", language)
                )
                self.assertIn(
                    f'<h1 class="legal-title">{cookies}</h1>', self.html("/cookies/", language)
                )

    def test_about_page_follows_language(self) -> None:
        for language, texts in OVER_ONS.items():
            with self.subTest(language=language):
                html = self.html("/over-ons/", language)
                for text in texts:
                    self.assertIn(text, html)

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("/privacy/", "de")
        self.assertIn('<h1 class="legal-title">Privacyverklaring</h1>', html)
        self.assertNotIn("Zurück zum Shop", html)
