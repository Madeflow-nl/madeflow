"""Checkout-fontlink met headinggewicht 500.

De checkout gebruikt rustige koppen in gewicht 500. Drie presets laden dat gewicht
niet (classic, modern, playful); dan valt de browser terug op 400 of 700 en klopt
het ontwerp niet. Alleen de checkout krijgt daarom een URL-variant; alle andere
pagina's houden exact de bestaande preset-URL.
"""

from __future__ import annotations

import re

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from branding.models import BrandKit
from branding.services.fonts import (
    FONT_PRESET_MAP,
    get_checkout_fonts_context_url,
    get_checkout_google_fonts_url,
    get_google_fonts_url,
)
from core.test_base import MadeFlowTestCase, TwoTenantTestCase


def _heading_url_name(preset: str) -> str:
    first = FONT_PRESET_MAP[preset]["heading"].split(",")[0].strip().strip("'\"")
    return first.replace(" ", "+")


class CheckoutFontUrlTests(MadeFlowTestCase):
    def test_elke_preset_vraagt_gewicht_500_voor_de_heading(self) -> None:
        for preset in FONT_PRESET_MAP:
            with self.subTest(preset=preset):
                url = get_checkout_google_fonts_url(preset)
                family = _heading_url_name(preset)
                match = re.search(rf"family={re.escape(family)}:([^&]+)", url)
                self.assertIsNotNone(match, url)
                spec = match.group(1) if match else ""
                weights = spec.split("@", 1)[1]
                # Eenvoudige lijst: 500 moet erin; bereik (warm): 500 valt binnen 300..700.
                if ".." in weights:
                    self.assertIn("300..700", weights)
                else:
                    self.assertIn("500", weights.split(";"))

    def test_andere_families_blijven_gelijk(self) -> None:
        for preset, data in FONT_PRESET_MAP.items():
            with self.subTest(preset=preset):
                original = data["google_url"].split("family=")[1:]
                variant = get_checkout_google_fonts_url(preset).split("family=")[1:]
                self.assertEqual(len(original), len(variant))
                heading = _heading_url_name(preset)
                for before, after in zip(original, variant, strict=True):
                    if not before.startswith(f"{heading}:"):
                        self.assertEqual(before, after)

    def test_bestaande_preset_url_ongewijzigd(self) -> None:
        voor = {preset: data["google_url"] for preset, data in FONT_PRESET_MAP.items()}
        for preset in FONT_PRESET_MAP:
            get_checkout_google_fonts_url(preset)
        self.assertEqual(voor, {p: d["google_url"] for p, d in FONT_PRESET_MAP.items()})

    @override_settings(BRANDKIT_ENABLED=True)
    def test_contextwaarde_volgt_de_variant_bij_branding_aan(self) -> None:
        self.assertEqual(
            get_checkout_fonts_context_url("modern"), get_checkout_google_fonts_url("modern")
        )
        self.assertEqual(get_checkout_fonts_context_url(None), "")

    @override_settings(BRANDKIT_ENABLED=False)
    def test_contextwaarde_leeg_bij_branding_uit(self) -> None:
        self.assertEqual(get_checkout_fonts_context_url("modern"), "")

    def test_onbekende_of_lege_preset_geeft_niets(self) -> None:
        self.assertEqual(get_checkout_google_fonts_url(""), "")
        self.assertEqual(get_checkout_google_fonts_url("bestaat-niet"), "")
        self.assertEqual(get_checkout_google_fonts_url("playful&family=Evil"), "")


@override_settings(ALLOWED_HOSTS=["*"], BRANDKIT_ENABLED=True)
class CheckoutFontContextTests(TwoTenantTestCase):
    def _zet_preset(self, preset: str) -> None:
        brandkit = BrandKit.load(self.tenant)
        brandkit.font_preset = preset
        brandkit.save()

    def test_checkout_rendert_de_variant(self) -> None:
        self._zet_preset("playful")
        resp = self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(
            resp.context["brandkit_google_fonts_url"], get_checkout_google_fonts_url("playful")
        )
        self.assertContains(resp, "Baloo+2:wght@400;500;600;700")

    def test_andere_pagina_houdt_de_gewone_url(self) -> None:
        self._zet_preset("playful")
        resp = self.client.get("/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(
            resp.context["brandkit_google_fonts_url"], get_google_fonts_url(self.tenant)
        )
        self.assertNotContains(resp, "Baloo+2:wght@400;500;600;700")

    def test_zonder_preset_blijft_de_fallback(self) -> None:
        self._zet_preset("")
        resp = self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.context["brandkit_google_fonts_url"], "")

    @override_settings(BRANDKIT_ENABLED=False)
    def test_branding_uit_blijft_leeg(self) -> None:
        self._zet_preset("playful")
        resp = self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.context["brandkit_google_fonts_url"], "")

    def test_variant_kost_geen_extra_query(self) -> None:
        self._zet_preset("")
        self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        with CaptureQueriesContext(connection) as zonder:
            self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self._zet_preset("playful")
        self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        with CaptureQueriesContext(connection) as met:
            self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(len(met.captured_queries), len(zonder.captured_queries))
