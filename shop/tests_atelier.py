"""Tests voor de homepage in het websiteontwerp Atelier (PLAN_DEMO_MAKERS stap 1).

Vast ligt: het ontwerp komt alleen met het thema aan en ``website_ontwerp == "atelier"``, en
teksten uit ``ontwerp_teksten`` gaan ge-escaped de pagina op.
"""

from __future__ import annotations

from unittest.mock import patch

from django.test import override_settings

from branding.models import BrandKit
from core.test_base import MadeFlowTestCase


@override_settings(ROOT_URLCONF="shop.urls")
class AtelierHomepageTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.website_theme_enabled = True
        self.tenant.hosting_mode = self.tenant.HOSTING_FULL
        self.tenant.save()
        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.website_ontwerp = "atelier"
        self.brandkit.ontwerp_teksten = {"woord": "Desem", "stelling": "Brood <script>x</script>"}
        self.brandkit.save()

    def test_atelier_met_thema_geeft_het_atelier_template(self) -> None:
        response = self.client.get("/", follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "webshop/ontwerpen/atelier/homepage.html")
        self.assertContains(response, "Desem")

    def test_teksten_gaan_geescaped_de_pagina_op(self) -> None:
        html = self.client.get("/", follow=True).content.decode()

        self.assertNotIn("<script>x</script>", html)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", html)

    def test_zonder_thema_blijft_de_gewone_homepage(self) -> None:
        self.tenant.website_theme_enabled = False
        self.tenant.save()

        response = self.client.get("/", follow=True)

        self.assertTemplateUsed(response, "webshop/homepage.html")
        self.assertTemplateNotUsed(response, "webshop/ontwerpen/atelier/homepage.html")

    def test_klassiek_blijft_de_thema_homepage(self) -> None:
        self.brandkit.website_ontwerp = "klassiek"
        self.brandkit.save()

        response = self.client.get("/", follow=True)

        self.assertTemplateUsed(response, "webshop/thema/homepage.html")
        self.assertTemplateNotUsed(response, "webshop/ontwerpen/atelier/homepage.html")

    def test_recensies_naast_elkaar_zonder_datum(self) -> None:
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()
        samenvatting = {
            "rating": 4.9,
            "review_count": 17,
            "reviews": [
                {
                    "author_name": "Mireille",
                    "rating": 5,
                    "text": "Heerlijk brood",
                    "relative_time_description": "3 jaar geleden",
                },
            ],
        }
        with patch(
            "core.services.google_reviews.get_review_summary", return_value=samenvatting
        ) as summary:
            html = self.client.get("/", follow=True).content.decode()

        sorteringen = [c.kwargs.get("sortering") for c in summary.call_args_list]
        self.assertIn("most_relevant", sorteringen)
        self.assertIn("Wat klanten zeggen", html)
        self.assertIn("17 Google-recensies", html)
        self.assertIn("Heerlijk brood", html)
        self.assertIn("Mireille", html)
        self.assertNotIn("3 jaar geleden", html)
