"""FAQ, bezorgteksten en openingstijden op homepage, themablok en footer (COMMIT_44C001)."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext

from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from orders.models import PickupLocation, PickupLocationTranslation
from pages.models import Page, PageSection
from pages.services import secties_voor_weergave
from products.models import Product, ProductPrice, ProductTranslation
from shop.models import FaqItem, FaqItemTranslation, TenantTextTranslation
from shop.services.translated_content import toon_vertaalde_instructies

RELATIE = {
    "faq": "faq_item",
    "tenant": "tenant",
    "pickup_location": "location",
    "product": "product",
}
MODEL = {
    "product": ProductTranslation,
    "faq": FaqItemTranslation,
    "tenant": TenantTextTranslation,
    "pickup_location": PickupLocationTranslation,
}


@override_settings(ALLOWED_HOSTS=["*"])
class TranslatedHomepageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.show_faq = True
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.delivery_area_text = "Bezorging in Zwolle"
        self.tenant.save()
        cache.clear()
        FaqItem.objects.filter(tenant=self.tenant).delete()
        self.faq = FaqItem.objects.create(
            tenant=self.tenant, question="Kan ik afhalen?", answer="Ja, op zaterdag."
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True, opening_hours="Za 8-14"
        )
        self.translate(self.faq, "faq", "question", "Can I pick up?")
        self.translate(self.faq, "faq", "answer", "Yes, on Saturday.")
        self.translate(self.tenant, "tenant", "delivery_area_text", "Delivery in Zwolle")
        self.translate(self.location, "pickup_location", "opening_hours", "Sat 8-14")

    def translate(self, source: Any, kind: str, veld: str, text: str) -> None:
        values = {
            "tenant": self.tenant,
            "field": veld,
            "language": "en",
            "text": text,
            "translation_version": 1,
            "source_hash": object_source_hash(source, kind, veld),
        }
        values[RELATIE[kind]] = source  # bij "tenant" is de bron de tenant zelf
        MODEL[kind].objects.create(**values)  # type: ignore[attr-defined]

    def html(self, language: str, theme: bool = False) -> str:
        if theme != self.tenant.website_theme_enabled:
            self.tenant.website_theme_enabled = theme
            self.tenant.save()
            cache.clear()
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_homepage_shows_translated_faq_delivery_and_hours(self) -> None:
        for theme in (False, True):
            with self.subTest(theme=theme):
                html = self.html("en", theme)
                self.assertIn("Can I pick up?", html)
                self.assertIn("Yes, on Saturday.", html)
                self.assertIn("Delivery in Zwolle", html)
                self.assertIn("Sat 8-14", html)
                self.assertNotIn("Kan ik afhalen?", html)
                self.assertNotIn("Za 8-14", html)

    def test_stale_text_falls_back_to_dutch_marked_and_dutch_is_unchanged(self) -> None:
        FaqItem.objects.filter(pk=self.faq.pk).update(question="Kan ik ophalen?")
        self.tenant.delivery_area_text = "Bezorging in heel Zwolle"
        self.tenant.save()
        html = self.html("en", theme=True)
        self.assertIn('<details lang="nl"><summary>Kan ik ophalen?</summary>', html)
        self.assertIn('<p class="notice"><span lang="nl">Bezorging in heel Zwolle</span>', html)
        dutch = self.html("nl", theme=True)
        self.assertIn("<details><summary>Kan ik ophalen?</summary>", dutch)
        self.assertIn("Za 8-14", dutch)
        self.assertNotIn("Sat 8-14", dutch)

    def test_theme_location_block_translates_hours_and_overlay_never_saves(self) -> None:
        page = Page.objects.create(tenant=self.tenant, title="Waar", slug="waar")
        PageSection.objects.create(
            tenant=self.tenant, page=page, section_type=PageSection.TYPE_LOCATIES
        )
        blok = secties_voor_weergave(page, "en")[0]
        location = blok["locaties"][0]
        self.assertEqual(location.opening_hours, "Sat 8-14")
        with self.assertRaises(ValueError):
            location.save()
        faq = FaqItem.objects.get(pk=self.faq.pk)
        toon_vertaalde_instructies(tenant=self.tenant, language="en", faq_items=[faq])
        with self.assertRaises(ValueError):
            faq.save()
        self.assertEqual(PickupLocation.objects.get(pk=self.location.pk).opening_hours, "Za 8-14")

    def test_query_delta_is_bounded_and_dutch_is_free(self) -> None:
        def count(language: str) -> int:
            client = Client()
            client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
            with CaptureQueriesContext(connection) as ctx:
                client.get("/", HTTP_HOST=self.TENANT_DOMAIN)
            return len(ctx.captured_queries)

        count("nl")
        # FAQ, locaties en winkelteksten op de pagina, de footerlocatie, de menutitels en
        # de huisstijl (view en contextprocessor delen één query, COMMIT_45).
        delta = count("en") - count("nl")
        self.assertLessEqual(delta, 6)
        for n in range(4):
            FaqItem.objects.create(tenant=self.tenant, question=f"Vraag {n}", answer="Ja.")
            PickupLocation.objects.create(tenant=self.tenant, name=f"Punt {n}", is_active=True)
        self.assertEqual(count("en") - count("nl"), delta)

    def test_featured_products_show_translated_explanation_and_literal_name(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="Pain aux céréales",
            short_description="Desem met zaden en pitten.",
            is_active=True,
            is_featured=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("4.50"), is_available=True
        )
        self.translate(product, "product", "short_description", "Sourdough with seeds.")
        for theme in (False, True):
            with self.subTest(theme=theme):
                html = self.html("en", theme)
                self.assertIn("Pain aux céréales", html)
                self.assertIn(">Sourdough with seeds.<", html)
                self.assertNotIn("Desem met zaden", html)
        Product.objects.filter(pk=product.pk).update(short_description="Desem met lijnzaad.")
        html = self.html("en", theme=True)
        self.assertIn('lang="nl">Desem met lijnzaad.<', html)
        page = Page.objects.create(tenant=self.tenant, title="Brood", slug="brood-blok")
        PageSection.objects.create(
            tenant=self.tenant, page=page, section_type=PageSection.TYPE_PRODUCTEN
        )
        Product.objects.filter(pk=product.pk).update(short_description="Desem met zaden en pitten.")
        shown = secties_voor_weergave(page, "en")[0]["producten"][0]
        self.assertEqual(shown.effective_short_description, "Sourdough with seeds.")
        self.assertEqual(shown.name, "Pain aux céréales")
