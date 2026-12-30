"""Vertaalde pagina-inhoud in bulk tonen (COMMIT_43)."""

from __future__ import annotations

import re
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext

from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from pages.models import (
    Page,
    PageSection,
    PageSectionItem,
    PageSectionItemTranslation,
    PageSectionTranslation,
    PageTranslation,
)
from pages.services import secties_voor_weergave
from pages.translated_content import toon_vertaalde_pagina, toon_vertaalde_secties

RELATIE = {"page": "page", "page_section": "section", "page_section_item": "item"}
MODEL = {
    "page": PageTranslation,
    "page_section": PageSectionTranslation,
    "page_section_item": PageSectionItemTranslation,
}


@override_settings(ALLOWED_HOSTS=["*"])
class TranslatedPageContentTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.website_theme_enabled = True
        self.tenant.save(update_fields=["language_pack", "website_theme_enabled"])
        cache.clear()
        self.page = Page.objects.create(
            tenant=self.tenant,
            title="Over ons",
            slug="ons-verhaal",
            page_type=Page.TYPE_CONTENT,
            meta_description="Wie wij zijn.",
        )
        self.tekst = self.blok(
            PageSection.TYPE_TEKST,
            order=1,
            heading="Ons verhaal",
            kicker="Sinds 1926",
            body="<p>Wij bakken met desem.</p>",
            link_url="/winkel/",
            link_text="Naar de winkel",
        )
        self.kaarten = self.blok(PageSection.TYPE_KAARTEN, order=2, heading="Waarom wij")
        self.kaart = self.item(self.kaarten, "Vers", "<p>Elke ochtend gebakken.</p>")
        self.translate(self.page, "page", "title", "About us")
        self.translate(self.page, "page", "meta_description", "Who we are.")
        for veld, tekst in (
            ("heading", "Our story"),
            ("kicker", "Since 1926"),
            ("body", "<p>We bake with sourdough.</p>"),
            ("link_text", "To the shop"),
        ):
            self.translate(self.tekst, "page_section", veld, tekst)
        self.translate(self.kaart, "page_section_item", "title", "Fresh")
        self.translate(self.kaart, "page_section_item", "body", "<p>Baked every morning.</p>")

    def blok(self, soort: str, **velden: Any) -> PageSection:
        return PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=soort, **velden
        )

    def item(self, sectie: PageSection, title: str, body: str = "") -> PageSectionItem:
        return PageSectionItem.objects.create(
            tenant=self.tenant, section=sectie, title=title, body=body
        )

    def translate(self, source: Any, kind: str, veld: str, text: str) -> None:
        MODEL[kind].objects.create(  # type: ignore[attr-defined]
            tenant=self.tenant,
            field=veld,
            language="en",
            text=text,
            translation_version=1,
            source_hash=object_source_hash(source, kind, veld),
            **{RELATIE[kind]: source},
        )

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/ons-verhaal/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_english_page_shows_translated_blocks_in_order_with_links_intact(self) -> None:
        html = self.html("en")
        self.assertIn("<h1>About us</h1>", html)
        self.assertIn('<a href="/ons-verhaal/">About us</a>', html)
        self.assertIn('content="Who we are."', html)
        self.assertLess(html.index("Our story"), html.index("Waarom wij"))
        for tekst in ("Since 1926", "<p>We bake with sourdough.</p>", "Fresh"):
            self.assertIn(tekst, html)
        self.assertIn('href="/winkel/">To the shop</a>', html)
        self.assertIn("<p>Baked every morning.</p>", html)
        self.assertNotIn("Wij bakken met desem.", html)

    def test_stale_or_missing_translation_falls_back_to_dutch(self) -> None:
        Page.objects.filter(pk=self.page.pk).update(title="Over onze bakkerij")
        PageSection.objects.filter(pk=self.tekst.pk).update(heading="Ons nieuwe verhaal")
        html = self.html("en")
        self.assertIn('<h1 lang="nl">Over onze bakkerij</h1>', html)
        self.assertIn('<a href="/ons-verhaal/">Over onze bakkerij</a>', html)
        self.assertIn("Ons nieuwe verhaal", html)
        self.assertNotIn("Our story", html)
        # De rest van het blok heeft nog een geldige vertaling.
        self.assertIn("Since 1926", html)
        dutch = self.html("nl")
        self.assertIn("<h1>Over onze bakkerij</h1>", dutch)
        self.assertNotIn("To the shop", dutch)

    def test_shop_name_items_keep_their_title_and_overlay_never_saves(self) -> None:
        nieuw = self.blok(PageSection.TYPE_NIEUW, order=3)
        product = self.item(nieuw, "Pain aux céréales", "<p>Nieuw deze week.</p>")
        self.translate(product, "page_section_item", "title", "Seed bread")
        self.translate(product, "page_section_item", "body", "<p>New this week.</p>")
        secties = list(PageSection.objects.filter(pk=nieuw.pk).prefetch_related("items"))
        toon_vertaalde_secties(tenant=self.tenant, language="en", secties=secties)
        shown = secties[0].items.all()[0]
        self.assertEqual((shown.title, shown.body), ("Pain aux céréales", "<p>New this week.</p>"))
        self.assertNotIn("title", shown.nl_terugval)
        page = Page.objects.get(pk=self.page.pk)
        toon_vertaalde_pagina(tenant=self.tenant, language="en", page=page)
        for instance in (page, shown):
            with self.subTest(model=type(instance).__name__), self.assertRaises(ValueError):
                instance.save()
        self.assertEqual(Page.objects.get(pk=self.page.pk).title, "Over ons")

    def test_one_query_per_model_type_however_many_blocks_and_items(self) -> None:
        def count(language: str) -> int:
            page = Page.objects.get(pk=self.page.pk)
            with CaptureQueriesContext(connection) as ctx:
                secties_voor_weergave(page, language)
            return len(ctx.captured_queries)

        self.assertEqual(count("en") - count("nl"), 2)
        before = count("en")
        for n in range(4):
            sectie = self.blok(PageSection.TYPE_KAARTEN, order=10 + n, heading=f"Blok {n}")
            for m in range(3):
                self.item(sectie, f"Kaart {n}.{m}")
        self.assertEqual(count("en"), before)

    def test_other_tenant_translation_is_never_shown(self) -> None:
        page = Page.objects.create(tenant=self.other_tenant, title="Over ons", slug="over-ons")
        sectie = PageSection.objects.create(
            tenant=self.other_tenant, page=page, section_type=PageSection.TYPE_TEKST, heading="Kop"
        )
        PageSectionTranslation.objects.create(
            tenant=self.other_tenant,
            section=sectie,
            field="heading",
            language="en",
            text="Heading",
            translation_version=1,
            source_hash=object_source_hash(sectie, "page_section", "heading"),
        )
        secties = list(PageSection.objects.filter(pk=sectie.pk).prefetch_related("items"))
        toon_vertaalde_secties(tenant=self.tenant, language="en", secties=secties)
        self.assertEqual(secties[0].heading, "Kop")
        self.assertIn("heading", secties[0].nl_terugval)
