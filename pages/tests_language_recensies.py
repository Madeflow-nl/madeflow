"""Recensieblokken en FAQ-kop in vier talen (tekstbatch 44T007)."""

from __future__ import annotations

import re
from typing import Any
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase
from pages.models import Page, PageSection
from shop.models import FaqItem

RIJEN = {
    "nl": (
        "<h2>Wat klanten zeggen</h2>",
        "<span>op Google · 3 recensies</span>",
        'aria-label="5 van 5 sterren"',
        "Alle recensies op Google &rarr;",
        ">Schrijf een recensie<",
    ),
    "en": (
        "<h2>What customers say</h2>",
        "<span>on Google · 3 reviews</span>",
        'aria-label="5 out of 5 stars"',
        "All reviews on Google &rarr;",
        ">Write a review<",
    ),
    "de": (
        "<h2>Was Kunden sagen</h2>",
        "<span>auf Google · 3 Bewertungen</span>",
        'aria-label="5 von 5 Sternen"',
        "Alle Bewertungen auf Google &rarr;",
        ">Bewertung schreiben<",
    ),
    "fr": (
        "<h2>Ce que disent nos clients</h2>",
        "<span>sur Google · 3 avis</span>",
        'aria-label="5 sur 5 étoiles"',
        "Tous les avis sur Google &rarr;",
        ">Rédiger un avis<",
    ),
}
ENKELVOUD = {"nl": "op Google · 1 recensie<", "en": "on Google · 1 review<"}
KLASSIEK = {
    "nl": (">Wat onze klanten zeggen<", ">Veelgestelde vragen<"),
    "en": (">What our customers say<", ">Frequently asked questions<"),
    "de": (">Was unsere Kunden sagen<", ">Häufige Fragen<"),
    "fr": (">Ce que disent nos clients<", ">Questions fréquentes<"),
}


def samenvatting(aantal: int) -> dict[str, Any]:
    return {
        "rating": 4.9,
        "review_count": aantal,
        "reviews": [{"rating": 5, "text": "Top.", "author_name": "Sanne"}],
    }


@override_settings(ALLOWED_HOSTS=["*"])
class ReviewBlocksLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.website_theme_enabled = True
        self.tenant.winkel_weergave = "rijen"
        self.tenant.google_place_id = "plaats 1"
        self.tenant.show_faq = True
        self.tenant.save()
        cache.clear()
        page = Page.objects.create(
            tenant=self.tenant, title="Recensies", slug="recensies", page_type=Page.TYPE_CONTENT
        )
        PageSection.objects.create(
            tenant=self.tenant, page=page, section_type=PageSection.TYPE_RECENSIES
        )
        FaqItem.objects.filter(tenant=self.tenant).delete()
        FaqItem.objects.create(tenant=self.tenant, question="Kan ik afhalen?", answer="Ja.")

    def html(self, path: str, language: str, aantal: int = 3) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        with mock.patch(
            "core.services.google_reviews.get_review_summary", return_value=samenvatting(aantal)
        ):
            response = client.get(path, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_row_review_block_follows_language(self) -> None:
        for language, texts in RIJEN.items():
            with self.subTest(language=language):
                html = self.html("/recensies/", language)
                for text in texts:
                    self.assertIn(text, html)
                self.assertIn("placeid=plaats%201", html)
        for language, text in ENKELVOUD.items():
            self.assertIn(text, self.html("/recensies/", language, aantal=1))

    def test_classic_homepage_reviews_and_faq_heading_follow_language(self) -> None:
        self.tenant.website_theme_enabled = False
        self.tenant.save()
        cache.clear()
        for language, texts in KLASSIEK.items():
            with self.subTest(language=language):
                html = self.html("/", language)
                for text in texts:
                    self.assertIn(text, html)

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("/recensies/", "en")
        self.assertIn(">Schrijf een recensie<", html)
        self.assertNotIn("Write a review", html)
