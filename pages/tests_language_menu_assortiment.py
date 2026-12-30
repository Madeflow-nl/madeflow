"""Menutitel van de systeempagina "assortiment" in vier talen (49T021)."""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from pages.models import Page, PageTranslation
from pages.services import ensure_system_pages

VERWACHT = {"nl": "Assortiment", "en": "Products", "de": "Sortiment", "fr": "Produits"}


@override_settings(ALLOWED_HOSTS=["*"])
class MenuAssortimentTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        ensure_system_pages(self.tenant)
        self.pagina = Page.objects.get(tenant=self.tenant, slug="assortiment")
        cache.clear()

    def menu(self, language: str) -> list[str]:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/over-ons/", HTTP_HOST=self.TENANT_DOMAIN)
        return [rij["title"] for rij in response.context["nav_pages"]]

    def test_standaardtitel_volgt_de_taal_in_elke_taal(self) -> None:
        for language, titel in VERWACHT.items():
            with self.subTest(language=language):
                self.assertIn(titel, self.menu(language))
        self.assertEqual(Page.objects.get(pk=self.pagina.pk).title, "Assortiment")

    def test_eigen_titel_en_eigen_vertaling_van_de_bakker_blijven(self) -> None:
        Page.objects.filter(pk=self.pagina.pk).update(title="Ons brood")
        self.assertIn("Ons brood", self.menu("en"))
        self.assertNotIn("Products", self.menu("en"))
        Page.objects.filter(pk=self.pagina.pk).update(title="Assortiment")
        self.pagina.refresh_from_db()
        PageTranslation.objects.create(
            tenant=self.tenant,
            page=self.pagina,
            field="title",
            language="en",
            text="Our bread",
            translation_version=1,
            source_hash=object_source_hash(self.pagina, "page", "title"),
        )
        self.assertIn("Our bread", self.menu("en"))
        self.assertNotIn("Products", self.menu("en"))

    def test_gewone_pagina_met_dezelfde_titel_volgt_de_standaard_niet(self) -> None:
        Page.objects.create(
            tenant=self.tenant,
            title="Assortiment",
            slug="ons-assortiment",
            page_type=Page.TYPE_CONTENT,
            show_in_nav=True,
            nav_order=5,
        )
        self.assertEqual(self.menu("de").count("Assortiment"), 1)
        self.assertEqual(self.menu("de").count("Sortiment"), 1)
