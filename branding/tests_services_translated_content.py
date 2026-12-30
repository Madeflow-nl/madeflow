"""Brandingcopy in de taal van de bezoeker, zonder cache of bron te raken (COMMIT_45)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from branding.models import BrandKit, BrandKitTranslation
from branding.services.translated_content import toon_vertaalde_huisstijl
from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash


@override_settings(ALLOWED_HOSTS=["*"])
class TranslatedBrandingTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()
        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.tagline = "Eerlijk brood uit Zwolle"
        self.brandkit.hero_title = "Vers van de bakker"
        self.brandkit.about_heading = "Ons verhaal"
        self.brandkit.about_text = "Wij bakken elke nacht met desem."
        self.brandkit.save()
        cache.clear()
        for veld, tekst in (
            ("tagline", "Honest bread from Zwolle"),
            ("hero_title", "Fresh from the baker"),
            ("about_heading", "Our story"),
            ("about_text", "We bake every night with sourdough."),
        ):
            BrandKitTranslation.objects.create(
                tenant=self.tenant,
                brandkit=self.brandkit,
                field=veld,
                language="en",
                text=tekst,
                translation_version=1,
                source_hash=object_source_hash(self.brandkit, "brandkit", veld),
            )

    def html(self, path: str, language: str, theme: bool = False) -> str:
        if theme != self.tenant.website_theme_enabled:
            self.tenant.website_theme_enabled = theme
            self.tenant.save(update_fields=["website_theme_enabled"])
            cache.clear()
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(path, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_homepage_shows_translated_hero_about_and_tagline(self) -> None:
        for theme in (False, True):
            with self.subTest(theme=theme):
                html = self.html("/", "en", theme)
                self.assertIn("Fresh from the baker", html)
                self.assertIn("Honest bread from Zwolle", html)
                self.assertNotIn("Vers van de bakker", html)
        # De klassieke homepage toont "Over ons" alleen met foto; het thema altijd.
        thema = self.html("/", "en", theme=True)
        self.assertIn("<h2>Our story</h2>", thema)
        self.assertIn("<p>We bake every night with sourdough.</p>", thema)
        self.assertNotIn("Wij bakken elke nacht", thema)

    def test_cache_and_source_stay_dutch_and_dutch_page_is_unchanged(self) -> None:
        self.html("/", "en", theme=True)
        cached = BrandKit.load(self.tenant)
        self.assertEqual(cached.about_text, "Wij bakken elke nacht met desem.")
        self.assertEqual(
            BrandKit.objects.get(pk=self.brandkit.pk).tagline, "Eerlijk brood uit Zwolle"
        )
        dutch = self.html("/", "nl", theme=True)
        self.assertIn("Vers van de bakker", dutch)
        self.assertNotIn("Fresh from the baker", dutch)

    def test_about_page_translated_and_stale_text_marked_dutch(self) -> None:
        html = self.html("/over-ons/", "en")
        self.assertIn("We bake every night with sourdough.", html)
        BrandKit.objects.filter(pk=self.brandkit.pk).update(about_text="Wij bakken met spelt.")
        cache.clear()
        html = self.html("/over-ons/", "en")
        self.assertIn('lang="nl">Wij bakken met spelt.', html)

    def test_overlay_refuses_save_and_foreign_tenant(self) -> None:
        brandkit = BrandKit.objects.get(pk=self.brandkit.pk)
        kleur = brandkit.color_accent
        toon_vertaalde_huisstijl(tenant=self.tenant, language="en", brandkit=brandkit)
        self.assertEqual(
            (brandkit.tagline, brandkit.color_accent), ("Honest bread from Zwolle", kleur)
        )
        with self.assertRaises(ValueError):
            brandkit.save()
        with self.assertRaises(ValueError):
            toon_vertaalde_huisstijl(
                tenant=self.other_tenant, language="en", brandkit=BrandKit.load(self.tenant)
            )
        with self.assertNumQueries(0):
            toon_vertaalde_huisstijl(
                tenant=self.tenant, language="nl", brandkit=BrandKit.load(self.tenant)
            )

    def test_view_and_context_processor_share_one_query_per_request(self) -> None:
        class Verzoek:
            pass

        verzoek = Verzoek()
        instanties = [BrandKit.objects.get(pk=self.brandkit.pk) for _ in range(2)]
        with self.assertNumQueries(1):
            for brandkit in instanties:
                toon_vertaalde_huisstijl(
                    tenant=self.tenant, language="en", brandkit=brandkit, request=verzoek
                )
        self.assertEqual(instanties[1].hero_title, "Fresh from the baker")
