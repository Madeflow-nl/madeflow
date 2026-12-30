"""Tests voor B6 (#12): font-validatie aan de bron + veilige render.

Twee lagen: de UitstralingForm weigert een vrije/vuile `font_preset` (buitendeur) en de
font-getters saniteren de vrije `font_family*`-fallback zodat een opgeslagen payload niet
uit de CSS-declaratie kan breken (render-vangnet, dekt admin-`|safe` én de shop-CSS).
"""

from __future__ import annotations

from django.core.cache import cache
from django.test import TestCase, override_settings

from branding.forms import UitstralingForm
from branding.models import BrandKit
from branding.services import (
    DEFAULT_FONT_BODY,
    DEFAULT_FONT_HEADING,
    DEFAULT_FONT_UI,
    get_font_family,
    get_font_family_heading,
    get_font_family_ui,
)
from core.models import Tenant
from core.test_base import MadeFlowTestCase

_INJECTION = "x;} body{display:none} .a{font-family:x"


class FontPresetFormValidationTests(MadeFlowTestCase):
    def test_known_preset_passes(self) -> None:
        form = UitstralingForm({"font_preset": "modern"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["font_preset"], "modern")

    def test_empty_preset_passes(self) -> None:
        form = UitstralingForm({"font_preset": ""}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_css_injection_rejected(self) -> None:
        form = UitstralingForm({"font_preset": "Arial;}"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("font_preset", form.errors)

    def test_script_payload_rejected(self) -> None:
        form = UitstralingForm({"font_preset": "</style><script>"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("font_preset", form.errors)


@override_settings(BRANDKIT_ENABLED=True)
class FontRenderVangnetTests(TestCase):
    def setUp(self) -> None:
        cache.clear()
        self.brandkit = BrandKit.load(Tenant.load())
        self.brandkit.font_preset = ""  # forceer de vrije-veld-fallback

    def tearDown(self) -> None:
        cache.clear()

    def test_legit_free_font_passes_through(self) -> None:
        self.brandkit.font_family = "'Comic Sans MS', cursive"
        self.brandkit.save()
        self.assertEqual(get_font_family(Tenant.load()), "'Comic Sans MS', cursive")

    def test_malicious_body_font_falls_back_to_default(self) -> None:
        self.brandkit.font_family = _INJECTION
        self.brandkit.save()
        self.assertEqual(get_font_family(Tenant.load()), DEFAULT_FONT_BODY)

    def test_malicious_heading_font_falls_back_to_default(self) -> None:
        self.brandkit.font_family_heading = _INJECTION
        self.brandkit.save()
        self.assertEqual(get_font_family_heading(Tenant.load()), DEFAULT_FONT_HEADING)

    def test_malicious_ui_font_falls_back_to_default(self) -> None:
        self.brandkit.font_family_ui = _INJECTION
        self.brandkit.save()
        self.assertEqual(get_font_family_ui(Tenant.load()), DEFAULT_FONT_UI)

    def test_preset_value_is_unchanged(self) -> None:
        """Een geldige preset blijft exact de gemapte (veilige) waarde."""
        self.brandkit.font_preset = "modern"
        self.brandkit.save()
        cache.clear()
        self.assertEqual(get_font_family(Tenant.load()), "'DM Sans', sans-serif")
