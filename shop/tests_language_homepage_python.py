"""Bezorgregel, recensieregel en standaardteksten van de homepage in vier talen (44T003)."""

from __future__ import annotations

import re
from typing import Any
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from branding.models import BrandKit
from core.test_base import TwoTenantTestCase
from orders.models import PickupLocation

KLASSIEK = {
    "nl": (
        "Di en vr in Zwolle &lt;oost&gt;",
        "Gratis bezorging vanaf €25",
        ">Meer over onze werkwijze",
    ),
    "en": ("Di en vr in Zwolle &lt;oost&gt;", "Free delivery from €25", ">More about how we work"),
    "de": ("Di en vr in Zwolle &lt;oost&gt;", "Kostenlose Lieferung ab €25", ">Mehr über unsere"),
    "fr": ("Di en vr à Zwolle &lt;oost&gt;", "Livraison gratuite dès €25", ">En savoir plus sur"),
}
THEMA = {
    "nl": ("gratis bezorgd vanaf €25", "op 2 Google-recensies"),
    "en": ("free delivery from €25", "from 2 Google reviews"),
    "de": ("kostenlos geliefert ab €25", "aus 2 Google-Bewertungen"),
    "fr": ("livraison gratuite dès €25", "sur 2 avis Google"),
}
ENKELVOUD = {
    "nl": "op 1 Google-recensie<",
    "en": "from 1 Google review<",
    "de": "aus 1 Google-Bewertung<",
    "fr": "sur 1 avis Google<",
}


def samenvatting(aantal: int) -> dict[str, Any]:
    return {
        "rating": 4.8,
        "review_count": aantal,
        "reviews": [{"rating": 5, "text": "Heerlijk brood."}],
    }


@override_settings(ALLOWED_HOSTS=["*"])
class HomepagePythonTextLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.delivery_area_text = "Zwolle <oost>"
        self.tenant.delivery_day_text = "Di en vr"
        self.tenant.free_shipping_threshold = 25
        self.tenant.google_place_id = "plaats-1"
        self.tenant.save()
        brandkit = BrandKit.load(self.tenant)
        brandkit.about_text = "Wij bakken elke nacht."
        brandkit.about_image = "branding/over.jpg"
        brandkit.about_link_url = "https://bakkerij.example/over-ons/"
        brandkit.about_link_text = ""
        brandkit.save()
        cache.clear()
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", is_active=True)

    def html(self, language: str, theme: bool, aantal: int = 2) -> str:
        if theme != self.tenant.website_theme_enabled:
            self.tenant.website_theme_enabled = theme
            self.tenant.save()
            cache.clear()
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        with mock.patch(
            "core.services.google_reviews.get_review_summary", return_value=samenvatting(aantal)
        ):
            response = client.get("/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_classic_delivery_line_and_about_link_follow_language(self) -> None:
        for language, texts in KLASSIEK.items():
            with self.subTest(language=language):
                html = self.html(language, theme=False)
                for text in texts:
                    self.assertIn(text, html)
                self.assertNotIn("Zwolle <oost>", html)

    def test_theme_delivery_and_review_count_follow_language(self) -> None:
        for language, texts in THEMA.items():
            with self.subTest(language=language):
                html = self.html(language, theme=True)
                for text in texts:
                    self.assertIn(text, html)
                self.assertIn(ENKELVOUD[language], self.html(language, theme=True, aantal=1))

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("en", theme=True)
        self.assertIn("op 2 Google-recensies", html)
        self.assertNotIn("Google reviews", html)
