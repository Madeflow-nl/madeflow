"""Tests voor de webshop-scoped --shop-* kleur-tokens in get_derived_color_tokens.

Deze tokens leven alleen op de publieke webshop; de globale K5-tokens
(--color-background/-text) blijven onaangeroerd (backoffice/kassa = 0 regressie).
"""

from __future__ import annotations

from django.core.cache import cache
from django.test import RequestFactory, TestCase

from core.models import Tenant

from .models import BrandKit
from .services import get_color_tokens, get_derived_color_tokens
from .views import brandkit_css


class ShopScopedColorTokensTest(TestCase):
    """get_derived_color_tokens levert vier webshop-scoped kleuren met contrast-omslag."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.brandkit = BrandKit.load(self.tenant)

    def tearDown(self) -> None:
        cache.clear()  # singleton-cache schoonhouden tussen tests

    def test_geen_shop_override_geeft_afgeleide_kleuren(self) -> None:
        # Lege shop-velden -> 0 regressie: tile volgt background_light (= live tile),
        # tile-tekst houdt de huidige accent/gedempte tonen.
        self.brandkit.shop_color_background = ""
        self.brandkit.shop_color_tile = ""
        self.brandkit.save()

        colors = get_color_tokens(self.tenant)
        derived = get_derived_color_tokens(self.tenant)
        self.assertEqual(derived["shop_bg"], colors["background"])
        self.assertEqual(derived["shop_tile"], colors["background_light"])
        self.assertEqual(derived["shop_card_text"], colors["text_accent"])
        self.assertEqual(derived["shop_card_muted"], colors["text_light"])

    def test_donkere_shop_achtergrond_geeft_witte_shop_text(self) -> None:
        # Donkere shop-achtergrond -> paginatekst kantelt naar wit voor leesbaarheid.
        self.brandkit.shop_color_background = "#1a1a1a"
        self.brandkit.save()

        derived = get_derived_color_tokens(self.tenant)
        self.assertEqual(derived["shop_bg"], "#1a1a1a")
        self.assertEqual(derived["shop_text"], "#ffffff")

    def test_donkere_tile_kantelt_beide_tile_tekstrollen_naar_wit(self) -> None:
        # Donkere tile -> zowel naam/prijs als gedempte tekst worden wit (leesbaar).
        self.brandkit.shop_color_tile = "#1a1a1a"
        self.brandkit.save()

        derived = get_derived_color_tokens(self.tenant)
        self.assertEqual(derived["shop_tile"], "#1a1a1a")
        self.assertEqual(derived["shop_card_text"], "#ffffff")
        self.assertEqual(derived["shop_card_muted"], "#ffffff")

    def test_globale_color_text_ongewijzigd_door_shop_velden(self) -> None:
        # Regressie-bewijs: shop-velden raken de globale tekstkleur NIET (backoffice/kassa).
        text_voor = get_color_tokens(self.tenant)["text"]

        self.brandkit.shop_color_background = "#1a1a1a"
        self.brandkit.shop_color_tile = "#222222"
        self.brandkit.save()

        text_na = get_color_tokens(self.tenant)["text"]
        self.assertEqual(text_voor, text_na)

    def test_brandkit_css_emit_alle_shop_vars(self) -> None:
        # Acceptance: brandkit_css rendert alle --shop-* vars; globale onveranderd.
        req = RequestFactory().get("/branding.css")
        req.tenant = self.tenant  # type: ignore[attr-defined]
        css = brandkit_css(req).content.decode()

        derived = get_derived_color_tokens(self.tenant)
        colors = get_color_tokens(self.tenant)
        self.assertIn(f"--shop-bg: {derived['shop_bg']};", css)
        self.assertIn(f"--shop-tile: {derived['shop_tile']};", css)
        self.assertIn(f"--shop-text: {derived['shop_text']};", css)
        self.assertIn(f"--shop-card-text: {derived['shop_card_text']};", css)
        self.assertIn(f"--shop-card-muted: {derived['shop_card_muted']};", css)
        self.assertIn(f"--shop-highlight: {derived['shop_highlight']};", css)
        self.assertIn(f"--shop-button-soft: {derived['shop_button_soft']};", css)
        self.assertIn(f"--color-background: {colors['background']};", css)
        self.assertIn(f"--color-text: {colors['text']};", css)


class ShopHighlightTokenTest(TestCase):
    """Goudlijn van de winkelweergave: thema-goud, anders het accent."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.brandkit = BrandKit.load(self.tenant)

    def tearDown(self) -> None:
        cache.clear()

    def test_zonder_goud_het_accent(self) -> None:
        self.brandkit.theme_color_highlight = ""
        self.brandkit.save()
        accent = get_color_tokens(self.tenant)["accent"]
        self.assertEqual(get_derived_color_tokens(self.tenant)["shop_highlight"], accent)

    def test_eigen_goud_wint(self) -> None:
        self.brandkit.theme_color_highlight = "#c8a45c"
        self.brandkit.save()
        self.assertEqual(get_derived_color_tokens(self.tenant)["shop_highlight"], "#c8a45c")
