"""Datumbalk boven de productenpagina in vier talen (tekstbatches 46T002 en 46T003)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

DATUMBALK = {
    "nl": (
        ">Voor welke dag?<",
        ">Dan weten we of je brood die dag gebakken kan worden.<",
        "x-text=\"locCollapsed ? 'Locatie' : 'Kies een locatie'\"",
        ">Datum<",
        "x-cloak>vandaag<",
        "x-cloak>vol<",
        ">Kies eerst een locatie<",
    ),
    "en": (
        ">For which day?<",
        ">Then we know whether your bread can be baked that day.<",
        "x-text=\"locCollapsed ? 'Location' : 'Choose a location'\"",
        ">Date<",
        "x-cloak>today<",
        "x-cloak>full<",
        ">Choose a location first<",
    ),
    "de": (
        ">Für welchen Tag?<",
        ">Dann wissen wir, ob dein Brot an diesem Tag gebacken werden kann.<",
        "x-text=\"locCollapsed ? 'Standort' : 'Wähle einen Standort'\"",
        ">Datum<",
        "x-cloak>heute<",
        "x-cloak>voll<",
        ">Wähle zuerst einen Standort<",
    ),
    "fr": (
        ">Pour quel jour ?<",  # harde spatie; split() maakt er een gewone spatie van
        ">Nous saurons ainsi si votre pain peut être cuit ce jour-là.<",
        "x-text=\"locCollapsed ? 'Lieu' : 'Choisissez un lieu'\"",
        "x-cloak>aujourd’hui<",
        "x-cloak>complet<",
        ">Choisissez d’abord un lieu<",
    ),
}

WEEKDAGEN = {
    "nl": "Ma Di Wo Do Vr Za Zo",
    "en": "Mo Tu We Th Fr Sa Su",
    "de": "Mo Di Mi Do Fr Sa So",
    "fr": "Lu Ma Me Je Ve Sa Di",
}


@override_settings(ALLOWED_HOSTS=["*"])
class DatumbalkLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.webshop_dag_vooraf = True
        self.tenant.website_theme_enabled = False
        self.tenant.save()
        cache.clear()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/assortiment/?browse=1", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_date_bar_follows_language(self) -> None:
        for language, texts in DATUMBALK.items():
            with self.subTest(language=language):
                html = self.html(language)
                for text in texts:
                    self.assertIn(text, html)

    def test_weekday_header_follows_language(self) -> None:
        for language, dagen in WEEKDAGEN.items():
            with self.subTest(language=language):
                kop = "".join(f"<span>{dag}</span>" for dag in dagen.split())
                self.assertIn(kop, self.html(language))

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("en")
        self.assertIn(">Voor welke dag?<", html)
        self.assertNotIn("For which day?", html)
