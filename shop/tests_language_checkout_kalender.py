"""Afhaal- en bezorgkalender van de checkout in vier talen (tekstbatch 49T015)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

WEEKDAGEN = {
    "nl": ("Ma", "Di", "Wo", "Do", "Vr", "Za", "Zo"),
    "en": ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"),
}
KIES_OPNIEUW = {
    "nl": "'Je eerder gekozen dag (%(dag)s) is niet meer beschikbaar: kies hieronder een andere dag.'"
    ".split('%(dag)s').join(dateUnavailableLabel)",
    "en": "'The day you chose earlier (%(dag)s) is no longer available: choose another day below.'",
    "de": "'Der zuvor gewählte Tag (%(dag)s) ist nicht mehr verfügbar: Wähle unten einen anderen Tag.'",
    "fr": "'Le jour choisi précédemment (%(dag)s) n’est plus disponible : choisissez un autre jour",
}


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutKalenderLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.save()
        cache.clear()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        html = re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))
        return html.replace("&#x27;", "'").replace("\\u0027", "'")

    def test_weekdagen_volgen_de_paginataal(self) -> None:
        for language, dagen in WEEKDAGEN.items():
            with self.subTest(language=language):
                html = self.html(language)
                rij = "".join(f'<span class="cal-weekday">{dag}</span>' for dag in dagen)
                self.assertIn(rij, html)
        self.assertNotIn('<span class="cal-weekday">ma</span>', self.html("en"))

    def test_vandaag_en_vol_en_herkiesmelding_in_de_paginataal(self) -> None:
        for language, zin in KIES_OPNIEUW.items():
            with self.subTest(language=language):
                self.assertIn(zin, self.html(language))
        en = self.html("en")
        self.assertIn("x-cloak>today</span>", en)
        self.assertIn("x-cloak>full</span>", en)
        self.assertNotIn("x-cloak>vandaag</span>", en)
        nl = self.html("nl")
        self.assertIn("x-cloak>vandaag</span>", nl)
        self.assertIn("x-cloak>vol</span>", nl)

    def test_herkiesdatum_in_de_paginataal(self) -> None:
        # De dag in de melding is alleen vertaald als de zin dat ook is (49T015).
        with open("static/js/webshop/checkout.js", encoding="utf-8") as bron:
            js = bron.read()
        self.assertIn(
            "this.dateUnavailableLabel = CalendarUtils.formatDateLabelTaal(this.selectedDate);", js
        )
