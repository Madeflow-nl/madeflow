"""Vertaalde productteksten op de server-gerenderde winkelpagina's (COMMIT_42C001)."""

from __future__ import annotations

import re
from typing import Any
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from core.translation_content import object_source_hash
from products.models import Product, ProductCategoryTranslation, ProductTranslation
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis


class TranslatedWinkelpaginaTests(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        # De thema-weergave is vertaald; het webshopjasje op het bestel-domein (ADR-0016, via
        # feature) nog niet. Deze tests bewaken de thema-weergave.
        thema = patch("shop.views.winkel.in_webshopjasje", return_value=False)
        thema.start()
        self.addCleanup(thema.stop)
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()
        self.translate(
            ProductTranslation,
            "product",
            self.lennox,
            "short_description",
            "Where good bread begins.",
        )
        self.translate(ProductCategoryTranslation, "category", self.meel, "name", "Flour")

    def translate(self, model: Any, kind: str, source: Any, veld: str, text: str) -> None:
        model.objects.create(
            tenant=self.tenant,
            field=veld,
            language="en",
            text=text,
            translation_version=1,
            source_hash=object_source_hash(source, kind, veld),
            **{kind: source},
        )

    def html(self, path: str, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(path, HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 200)
        # djlint zet witruimte rond tags en voor het optionele lang-attribuut ("<h1 >");
        # in HTML telt die niet, dus de vergelijking negeert hem.
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_product_page_shows_translation_in_page_meta_and_jsonld(self) -> None:
        html = self.html(self.url, "en")
        # Productnaam is een eigennaam: letterlijk, zonder lang-markering (COMMIT_42C002).
        self.assertIn("<h1>Tarwebloem Lennox van Landgoud</h1>", html)
        self.assertIn('"name": "Tarwebloem Lennox van Landgoud"', html)
        self.assertIn('<p class="pp__kort">Where good bread begins.</p>', html)
        # De zoektekst (via feature) zet gewicht en prijs achter de korte tekst; dat deel is nog NL.
        self.assertIn('content="Where good bread begins. ', html)
        self.assertIn(">Flour<", html)
        self.assertNotIn("Het begin van een goed brood.", html)

    def test_overview_and_category_use_the_same_text(self) -> None:
        for path in ("/winkel/", f"/winkel/{self.meel.slug}/"):
            with self.subTest(path=path):
                html = self.html(path, "en")
                self.assertIn("<h3>Tarwebloem Lennox van Landgoud</h3>", html)
                self.assertIn("<p>Where good bread begins.</p>", html)

    def test_stale_or_missing_translation_falls_back_marked_as_dutch(self) -> None:
        Product.objects.filter(pk=self.lennox.pk).update(short_description="Nu met spelt.")
        html = self.html(self.url, "en")
        self.assertIn('<p class="pp__kort" lang="nl">Nu met spelt.</p>', html)
        self.assertNotIn("Where good bread begins.", html)
        # Een gewijzigde naam verschijnt gewoon zoals getypt, nooit als NL gemarkeerd.
        Product.objects.filter(pk=self.lennox.pk).update(name="Pain aux céréales")
        html = self.html(self.url, "en")
        self.assertIn("<h1>Pain aux céréales</h1>", html)

    def test_dutch_page_is_unchanged_and_costs_no_extra_query(self) -> None:
        html = self.html(self.url, "nl")
        self.assertIn("<h1>Tarwebloem Lennox van Landgoud</h1>", html)
        self.assertNotIn('lang="nl">Tarwebloem', html)

        def count(language: str) -> int:
            client = Client()
            client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
            with CaptureQueriesContext(connection) as ctx:
                client.get(self.url, HTTP_HOST=HOST)
            return len(ctx.captured_queries)

        # Product en categorie, plus de huisstijl uit de contextprocessor (COMMIT_45).
        self.assertLessEqual(count("en") - count("nl"), 3)
