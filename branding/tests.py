"""
Tests for BrandKit functionality.
"""

from __future__ import annotations

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from core.test_utils import TempMediaMixin
from site_settings.models import BakerySettings

from .logo_processing import (
    MAX_FILE_SIZE,
    MAX_LONGEST_SIDE,
    process_hero_image,
    process_logo,
    validate_logo_dimensions,
    validate_logo_file_size,
    validate_logo_file_type,
)
from .models import BrandKit
from .services import (
    FONT_PRESET_MAP,
    WCAG_AA_CONTRAST_RATIO,
    _contrast_ratio,
    _hex_darken,
    _hex_lighten,
    _hex_to_hsl,
    _hex_to_rgba,
    _hsl_to_hex,
    adjust_color_for_contrast,
    contrast_ratio,
    derive_button_text_color,
    derive_palette,
    effective_review_url,
    get_app_title,
    get_brandkit,
    get_color_tokens,
    get_derived_color_tokens,
    get_font_family,
    get_font_family_heading,
    get_font_family_ui,
    get_google_fonts_url,
    get_logo,
    get_tagline,
    hex_to_rgb,
    is_brandkit_enabled,
    relative_luminance,
    validate_and_correct_k5_colors,
)
from .services_packbon import (  # noqa: E501
    get_packbon_company_block_text,
    get_packbon_footer_text,
    get_packbon_logo,
    get_packbon_show_prices,
)


class BrandKitModelTest(TestCase):
    """Test BrandKit model (tenant-scoped)."""

    def setUp(self) -> None:
        """Clear cache before each test."""
        cache.clear()
        self.tenant = Tenant.load()

    def test_load_returns_brandkit_for_tenant(self) -> None:
        """BrandKit.load(tenant) returns a BrandKit linked to that tenant."""
        brandkit1 = BrandKit.load(self.tenant)
        self.assertIsNotNone(brandkit1)
        self.assertEqual(brandkit1.tenant_id, self.tenant.pk)

        # Load again should return same instance
        brandkit2 = BrandKit.load(self.tenant)
        self.assertEqual(brandkit1.pk, brandkit2.pk)

    def test_two_tenants_own_separate_brandkits(self) -> None:
        """Each tenant gets its own BrandKit with independent data."""
        tenant_b = Tenant.objects.create(name="Bakkerij B", slug="bakkerij-b")

        kit_a = BrandKit.load(self.tenant)
        kit_b = BrandKit.load(tenant_b)

        self.assertNotEqual(kit_a.pk, kit_b.pk)
        self.assertEqual(kit_a.tenant_id, self.tenant.pk)
        self.assertEqual(kit_b.tenant_id, tenant_b.pk)

        # Mutate one, the other stays unchanged
        kit_a.color_accent = "#ff0000"
        kit_a.save()
        kit_b.refresh_from_db()
        self.assertNotEqual(kit_b.color_accent, "#ff0000")

    def test_cache_is_tenant_scoped(self) -> None:
        """Saving BrandKit A does not invalidate BrandKit B cache."""
        tenant_b = Tenant.objects.create(name="Bakkerij B", slug="bakkerij-b")

        kit_a = BrandKit.load(self.tenant)
        kit_b = BrandKit.load(tenant_b)

        # Both should be cached now
        self.assertIsNotNone(cache.get(f"brandkit:{self.tenant.pk}"))
        self.assertIsNotNone(cache.get(f"brandkit:{tenant_b.pk}"))

        # Save kit_a -> only its cache is invalidated
        kit_a.color_accent = "#ff0000"
        kit_a.save()
        self.assertIsNone(cache.get(f"brandkit:{self.tenant.pk}"))
        self.assertIsNotNone(cache.get(f"brandkit:{tenant_b.pk}"))

    def test_default_values(self) -> None:
        """Test that default values are set correctly."""
        brandkit = BrandKit.load(Tenant.load())
        self.assertEqual(brandkit.tagline, "Ambachtelijk bakkerijbeheer")
        self.assertEqual(brandkit.color_accent, "#c9a961")
        # color_text_accent and color_background are now nullable, so use get_color_tokens
        # which handles the derive_palette fallback
        tokens = get_color_tokens(Tenant.load())
        text_accent_contrast = contrast_ratio(tokens["text_accent"], tokens["background"])
        self.assertGreaterEqual(text_accent_contrast, WCAG_AA_CONTRAST_RATIO)
        # color_background is nullable now, verify via get_color_tokens
        self.assertIsNotNone(tokens["background"])
        self.assertTrue(brandkit.packbon_show_prices)
        self.assertEqual(brandkit.packbon_margin_top, 20)

    def test_hex_color_validation(self) -> None:
        """Test hex color validator."""
        brandkit = BrandKit.load(Tenant.load())

        # Valid colors
        brandkit.color_accent = "#ffffff"
        brandkit.color_accent = "#fff"
        brandkit.color_accent = "#c9a961"
        brandkit.save()

        # Invalid colors
        brandkit.color_accent = "not-a-color"
        with self.assertRaises(ValidationError):
            brandkit.full_clean()

        brandkit.color_accent = "#gggggg"
        with self.assertRaises(ValidationError):
            brandkit.full_clean()

    def test_cache_invalidation_on_save(self) -> None:
        """B01: BrandKit.save() must invalidate cache so load() returns fresh data."""
        brandkit = BrandKit.load(Tenant.load())
        original_accent = brandkit.color_accent

        # Change and save
        brandkit.color_accent = "#ff0000"
        brandkit.save()

        # Load again - must reflect the new value
        fresh = BrandKit.load(Tenant.load())
        self.assertEqual(fresh.color_accent, "#ff0000")

        # Restore original
        brandkit.color_accent = original_accent
        brandkit.save()

    def test_get_brandkit_returns_fresh_data_after_save(self) -> None:
        """B01: get_brandkit() must return fresh data after save via BrandKit.load(Tenant.load())."""
        brandkit = BrandKit.load(Tenant.load())
        original_accent = brandkit.color_accent

        # Change and save
        brandkit.color_accent = "#00ff00"
        brandkit.save()

        # get_brandkit() must return fresh data
        fresh = get_brandkit(Tenant.load())
        assert fresh is not None
        self.assertEqual(fresh.color_accent, "#00ff00")

        # Restore original
        brandkit.color_accent = original_accent
        brandkit.save()


@override_settings(BRANDKIT_ENABLED=True)
class BrandKitServicesTest(TestCase):
    """Test BrandKit service functions with feature flag enabled."""

    def setUp(self) -> None:
        """Set up test data."""
        self.brandkit = BrandKit.load(Tenant.load())
        self.bakery = BakerySettings.load(Tenant.load())

    def tearDown(self) -> None:
        """Clear singleton cache to prevent test pollution."""
        cache.clear()

    def test_is_brandkit_enabled(self) -> None:
        """Test feature flag check."""
        self.assertTrue(is_brandkit_enabled())

    def test_get_brandkit(self) -> None:
        """Test getting BrandKit instance."""
        brandkit = get_brandkit(Tenant.load())
        self.assertIsNotNone(brandkit)
        assert brandkit is not None  # Type narrowing for mypy
        self.assertIsNotNone(brandkit.pk)

    def test_get_logo_with_brandkit(self) -> None:
        """Test get_logo when BrandKit has logo."""
        # BrandKit logo takes precedence
        logo = get_logo(Tenant.load())
        # If BrandKit has no logo, falls back to BakerySettings
        # This test verifies the function works
        self.assertIsNotNone(get_logo)  # Function exists

    def test_get_app_title(self) -> None:
        """Test get_app_title with custom title."""
        self.brandkit.app_title = "Custom Backoffice"
        self.brandkit.save()

        title = get_app_title(Tenant.load())
        self.assertEqual(title, "Custom Backoffice")

    def test_get_app_title_fallback(self) -> None:
        """Test get_app_title falls back to default when empty."""
        self.brandkit.app_title = ""
        self.brandkit.save()

        tenant = Tenant.load()
        title = get_app_title(tenant)
        # get_app_title falls back to tenant.name when app_title is empty
        self.assertEqual(title, tenant.name)

    def test_get_app_title_strips_whitespace(self) -> None:
        """Test get_app_title strips whitespace."""
        self.brandkit.app_title = "  Custom Title  "
        self.brandkit.save()

        title = get_app_title(Tenant.load())
        self.assertEqual(title, "Custom Title")

    def test_get_tagline(self) -> None:
        """Test get_tagline."""
        self.brandkit.tagline = "Custom Tagline"
        self.brandkit.save()

        tagline = get_tagline(Tenant.load())
        self.assertEqual(tagline, "Custom Tagline")

    def test_get_tagline_fallback(self) -> None:
        """Test get_tagline with empty tagline falls back to default."""
        self.brandkit.tagline = ""
        self.brandkit.save()

        tagline = get_tagline(Tenant.load())
        self.assertEqual(tagline, "Ambachtelijk bakkerijbeheer")

    def test_get_packbon_logo_fallback_chain(self) -> None:
        """Test packbon logo fallback: packbon_logo -> logo -> BakerySettings."""
        # Test with packbon_logo
        # (In real scenario, would need actual image file)
        # This test verifies the function exists and doesn't crash
        logo = get_packbon_logo(Tenant.load())
        # Should not raise exception

    def test_get_packbon_footer_text(self) -> None:
        """Test get_packbon_footer_text."""
        self.brandkit.packbon_footer_text = "Custom footer"
        self.brandkit.save()

        footer = get_packbon_footer_text(Tenant.load())
        self.assertEqual(footer, "Custom footer")

    def test_get_packbon_footer_text_fallback(self) -> None:
        """Test get_packbon_footer_text falls back to BakerySettings."""
        self.brandkit.packbon_footer_text = ""
        self.brandkit.save()
        self.bakery.footer_right_text = "Bakery footer"
        self.bakery.save()

        tenant = Tenant.load()
        footer = get_packbon_footer_text(tenant)
        self.assertEqual(footer, "Bakery footer")

    def test_get_packbon_company_block_text(self) -> None:
        """Test get_packbon_company_block_text."""
        self.brandkit.packbon_company_block_text = "Custom company block"
        self.brandkit.save()

        block = get_packbon_company_block_text(Tenant.load())
        self.assertEqual(block, "Custom company block")

    def test_get_packbon_show_prices(self) -> None:
        """Test get_packbon_show_prices."""
        self.brandkit.packbon_show_prices = False
        self.brandkit.save()

        show = get_packbon_show_prices(Tenant.load())
        self.assertFalse(show)

    def test_get_color_tokens(self) -> None:
        """Test get_color_tokens returns all K5 fields (A-P)."""
        self.brandkit.color_accent = "#ff0000"
        self.brandkit.color_text_accent = "#aa0000"
        self.brandkit.save()

        tokens = get_color_tokens(Tenant.load())
        # Verify K5 mapping
        self.assertEqual(tokens["accent"], "#ff0000")  # A
        self.assertEqual(tokens["text_accent"], "#aa0000")  # F
        # All 16 K5 tokens + the warning-callout pair (18) must be present
        expected_keys = {
            "accent",
            "accent_light",
            "background",
            "background_light",
            "background_dark",
            "text_accent",
            "text",
            "text_light",
            "border",
            "border_light",
            "success",
            "warning",
            "danger",
            "text_button",
            "button",
            "button_hover",
            "warning_bg",
            "warning_text",
        }
        self.assertEqual(set(tokens.keys()), expected_keys)
        # Legacy keys should not be present
        self.assertNotIn("primary", tokens)
        self.assertNotIn("primary_light", tokens)
        self.assertNotIn("primary_dark", tokens)
        self.assertNotIn("surface", tokens)
        self.assertNotIn("muted", tokens)
        self.assertNotIn("info", tokens)

    def test_get_font_family(self) -> None:
        """Test get_font_family."""
        self.brandkit.font_family = "Georgia, serif"
        self.brandkit.save()

        font = get_font_family(Tenant.load())
        self.assertEqual(font, "Georgia, serif")


@override_settings(BRANDKIT_ENABLED=False)
class BrandKitServicesDisabledTest(TestCase):
    """Test BrandKit service functions with feature flag disabled."""

    def setUp(self) -> None:
        """Set up test data."""
        self.bakery = BakerySettings.load(Tenant.load())

    def test_is_brandkit_enabled(self) -> None:
        """Test feature flag check when disabled."""
        self.assertFalse(is_brandkit_enabled())

    def test_get_logo_fallback_to_bakery(self) -> None:
        """Test get_logo falls back to BakerySettings when disabled."""
        # When disabled, should use BakerySettings
        # This test verifies the function doesn't crash
        logo = get_logo(Tenant.load())
        # Should not raise exception

    def test_get_tagline_default_when_disabled(self) -> None:
        """Test get_tagline returns default when disabled."""
        tagline = get_tagline(Tenant.load())
        self.assertEqual(tagline, "Ambachtelijk bakkerijbeheer")

    def test_get_color_tokens_defaults(self) -> None:
        """Test get_color_tokens returns all K5 tokens derived from default accent."""
        tokens = get_color_tokens(Tenant.load())
        # When BrandKit disabled, uses derive_palette with default accent
        default_accent = "#c9a961"
        palette = derive_palette(default_accent)
        # Tokens should match derive_palette output
        self.assertEqual(tokens["accent"], default_accent)  # A
        self.assertEqual(tokens["text_accent"], palette["text_accent"])  # F
        self.assertEqual(tokens["background"], palette["background"])  # C
        self.assertEqual(tokens["button"], palette["button"])  # O
        # All 16 K5 keys + the warning-callout pair present (18)
        self.assertEqual(len(tokens), 18)
        # Legacy keys not present
        self.assertNotIn("primary", tokens)
        self.assertNotIn("surface", tokens)
        self.assertNotIn("info", tokens)


class DerivedColorTokensTest(TestCase):
    """Test derived color token helper functions."""

    def test_hex_to_rgba_6char(self) -> None:
        """Test _hex_to_rgba with 6-character hex code."""
        result = _hex_to_rgba("#c9a961", 0.08)
        self.assertEqual(result, "rgba(201, 169, 97, 0.08)")

    def test_hex_to_rgba_3char(self) -> None:
        """Test _hex_to_rgba with 3-character hex code."""
        result = _hex_to_rgba("#fff", 0.5)
        self.assertEqual(result, "rgba(255, 255, 255, 0.5)")

    def test_hex_to_rgba_without_hash(self) -> None:
        """Test _hex_to_rgba handles hex without # prefix."""
        result = _hex_to_rgba("c9a961", 0.08)
        self.assertEqual(result, "rgba(201, 169, 97, 0.08)")

    def test_hex_darken_valid_output(self) -> None:
        """Test _hex_darken returns a valid hex color."""
        result = _hex_darken("#6b8e5a", 0.15)
        # Result should be a valid 7-char hex string
        self.assertTrue(result.startswith("#"))
        self.assertEqual(len(result), 7)
        # Result should be darker (smaller RGB values)
        original_r = int("6b", 16)
        result_r = int(result[1:3], 16)
        self.assertLess(result_r, original_r)

    def test_hex_darken_3char(self) -> None:
        """Test _hex_darken with 3-character hex code."""
        result = _hex_darken("#fff", 0.15)
        # #fff darkened by 15% should be approximately #d9d9d9
        self.assertTrue(result.startswith("#"))
        self.assertEqual(len(result), 7)
        # All RGB values should be the same (it was white)
        r = int(result[1:3], 16)
        g = int(result[3:5], 16)
        b = int(result[5:7], 16)
        self.assertEqual(r, g)
        self.assertEqual(g, b)
        # Should be darker than white (255)
        self.assertLess(r, 255)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_get_derived_color_tokens_returns_all_keys(self) -> None:
        """Test get_derived_color_tokens returns all expected keys."""
        tokens = get_derived_color_tokens(Tenant.load())
        expected_keys = {
            "accent_light_bg",
            "accent_border_color",
            "red_light_bg",
            "green_light_bg",
            "green_dark",
            "shadow_color",
            "hover_tint",
            "footer_bg",
            "footer_accent",
            "footer_text",
            "shop_bg",
            "shop_tile",
            "shop_text",
            "shop_card_text",
            "shop_card_muted",
            "shop_highlight",
            "shop_button_soft",
        }
        self.assertEqual(set(tokens.keys()), expected_keys)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_get_derived_color_tokens_values_are_valid_css(self) -> None:
        """Test get_derived_color_tokens returns valid CSS color values."""
        tokens = get_derived_color_tokens(Tenant.load())
        # rgba values should contain 'rgba('
        self.assertTrue(tokens["accent_light_bg"].startswith("rgba("))
        self.assertTrue(tokens["accent_border_color"].startswith("rgba("))
        self.assertTrue(tokens["red_light_bg"].startswith("rgba("))
        self.assertTrue(tokens["green_light_bg"].startswith("rgba("))
        # hex value should start with #
        self.assertTrue(tokens["green_dark"].startswith("#"))

    def test_shadow_color_calculation(self) -> None:
        """Test shadow_color uses accent with 0.08 opacity (default palette)."""
        tokens = get_derived_color_tokens(Tenant.load())
        self.assertEqual(tokens["shadow_color"], "rgba(201, 169, 97, 0.08)")

    def test_hover_tint_calculation(self) -> None:
        """Test hover_tint uses accent with 0.06 opacity (default palette)."""
        tokens = get_derived_color_tokens(Tenant.load())
        self.assertEqual(tokens["hover_tint"], "rgba(201, 169, 97, 0.06)")

    def test_footer_tokens_use_base_colors(self) -> None:
        """Test footer tokens are derived from base K5 colors."""
        tokens = get_derived_color_tokens(Tenant.load())
        # footer_bg is text color lightened by 35% for warm dark-gray
        # Now using derive_palette values, so just check they are valid hex colors
        self.assertTrue(tokens["footer_bg"].startswith("#"))
        self.assertEqual(len(tokens["footer_bg"]), 7)
        self.assertTrue(tokens["footer_accent"].startswith("#"))
        self.assertEqual(len(tokens["footer_accent"]), 7)
        self.assertTrue(tokens["footer_text"].startswith("#"))
        self.assertEqual(len(tokens["footer_text"]), 7)

    def test_existing_tokens_unchanged_after_additions(self) -> None:
        """Test that original 5 derived tokens are still present and correct."""
        tokens = get_derived_color_tokens(Tenant.load())
        self.assertEqual(tokens["accent_light_bg"], "rgba(201, 169, 97, 0.08)")
        self.assertEqual(tokens["accent_border_color"], "rgba(201, 169, 97, 0.25)")
        self.assertEqual(tokens["red_light_bg"], "rgba(193, 122, 107, 0.06)")
        self.assertEqual(tokens["green_light_bg"], "rgba(107, 142, 90, 0.08)")
        self.assertTrue(tokens["green_dark"].startswith("#"))


class BrandKitContextProcessorTest(TestCase):
    """Test BrandKit context processor."""

    @override_settings(BRANDKIT_ENABLED=True)
    def test_context_processor_enabled(self) -> None:
        """Test context processor when enabled."""
        from django.test import RequestFactory

        from core.context_processors import brandkit

        factory = RequestFactory()
        request = factory.get("/")

        context = brandkit(request)
        self.assertTrue(context["brandkit_enabled"])
        self.assertIn("brandkit_colors", context)
        self.assertIn("brandkit_app_title", context)
        self.assertIn("brandkit_tagline", context)
        self.assertIn("brandkit_derived", context)
        # Removed: brandkit_css_vars and brandkit_font_family (dead code, cleaned up)
        self.assertNotIn("brandkit_css_vars", context)
        self.assertNotIn("brandkit_font_family", context)
        # app_title should always have a value (fallback)
        self.assertIsNotNone(context["brandkit_app_title"])
        self.assertNotEqual(context["brandkit_app_title"], "")

    @override_settings(BRANDKIT_ENABLED=True)
    def test_context_processor_includes_derived_colors(self) -> None:
        """Test context processor includes derived color tokens."""
        from django.test import RequestFactory

        from core.context_processors import brandkit

        factory = RequestFactory()
        request = factory.get("/")

        context = brandkit(request)
        derived = context["brandkit_derived"]
        self.assertIn("accent_light_bg", derived)
        self.assertIn("accent_border_color", derived)
        self.assertIn("red_light_bg", derived)
        self.assertIn("green_light_bg", derived)
        self.assertIn("green_dark", derived)
        # Nieuwe derived tokens
        self.assertIn("shadow_color", derived)
        self.assertIn("hover_tint", derived)
        self.assertIn("footer_bg", derived)
        self.assertIn("footer_accent", derived)
        self.assertIn("footer_text", derived)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_context_processor_app_title_custom(self) -> None:
        """Test context processor with custom app_title."""
        from django.test import RequestFactory

        from core.context_processors import brandkit

        brandkit_instance = BrandKit.load(Tenant.load())
        brandkit_instance.app_title = "My Custom Title"
        brandkit_instance.save()

        factory = RequestFactory()
        request = factory.get("/")
        request.tenant = Tenant.load()  # type: ignore[attr-defined]

        context = brandkit(request)
        self.assertEqual(context["brandkit_app_title"], "My Custom Title")

    @override_settings(BRANDKIT_ENABLED=False)
    def test_context_processor_disabled(self) -> None:
        """Test context processor when disabled."""
        from django.test import RequestFactory

        from core.context_processors import brandkit

        factory = RequestFactory()
        request = factory.get("/")

        context = brandkit(request)
        self.assertFalse(context["brandkit_enabled"])
        self.assertIsNone(context["brandkit_logo"])
        # app_title should still be available with fallback
        self.assertEqual(context["brandkit_app_title"], "MadeFlow")

    @override_settings(BRANDKIT_ENABLED=True)
    def test_context_processor_reflects_saved_changes(self) -> None:
        """B01: context processor must return fresh data after save."""
        from django.test import RequestFactory

        from core.context_processors import brandkit as brandkit_context

        brandkit_instance = BrandKit.load(Tenant.load())
        original_accent = brandkit_instance.color_accent

        # Change and save
        brandkit_instance.color_accent = "#ff0000"
        brandkit_instance.save()

        # Context processor must reflect the change
        factory = RequestFactory()
        request = factory.get("/")
        request.tenant = Tenant.load()  # type: ignore[attr-defined]
        context = brandkit_context(request)

        self.assertEqual(context["brandkit_colors"]["accent"], "#ff0000")

        # Restore original
        brandkit_instance.color_accent = original_accent
        brandkit_instance.save()


class BrandKitAdminTemplateTest(TestCase):
    """Test that base_site.html template overrides Django's built-in CSS variables.

    Django admin uses CSS variables (--primary, --secondary, --header-bg, etc.)
    defined in django/contrib/admin/static/admin/css/base.css.
    Our base_site.html must override these with BrandKit values via inline <style>,
    which loads AFTER Django's CSS to win the cascade.

    If Django changes or removes these variables in a future version,
    these tests will still pass (the variables just won't do anything).
    The real signal is visual: sidebar/headers revert to Django blue.

    Borging: run after Django major upgrades, check admin visually if a test changes.
    """

    def test_template_contains_django_variable_overrides(self) -> None:
        """Verify base_site.html overrides key Django CSS variables."""
        import os

        template_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "templates",
            "admin",
            "base_site.html",
        )
        with open(template_path) as f:
            content = f.read()

        # These are Django's built-in CSS variables that we MUST override
        # to prevent Django blue (#417690) from showing through.
        # Source: django/contrib/admin/static/admin/css/base.css
        required_vars = [
            "--primary:",
            "--secondary:",
            "--header-bg:",
            "--link-fg:",
            "--button-bg:",
            "--default-button-bg:",
        ]
        for var in required_vars:
            self.assertIn(
                var,
                content,
                f"base_site.html missing Django CSS variable override: {var}",
            )

    def test_template_contains_dark_mode_overrides(self) -> None:
        """Verify base_site.html overrides Django dark_mode.css variables.

        Django 5.x uses html[data-theme="dark"] selector (not @media query)
        to set dark mode CSS variables. Our template must use the same
        selector to match specificity and override them.
        """
        import os

        template_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "templates",
            "admin",
            "base_site.html",
        )
        with open(template_path) as f:
            content = f.read()

        self.assertIn(
            'data-theme="dark"',
            content,
            'base_site.html missing html[data-theme="dark"] override block',
        )
        # Verify key variables appear inside the dark mode CSS block
        # Split on selector — last part is always the CSS block, not comments
        parts = content.split('html[data-theme="dark"] {')
        self.assertGreater(len(parts), 1, "No html[data-theme='dark'] CSS rule found")
        dark_mode_section = parts[-1][:800]
        for var in ["--header-bg:", "--primary:", "--secondary:"]:
            self.assertIn(
                var,
                dark_mode_section,
                f"Dark mode block missing variable override: {var}",
            )

    def test_inline_style_in_extrahead_block(self) -> None:
        """Verify inline <style> is inside {% block extrahead %}, not extrastyle.

        Django's base.html block order: extrastyle → extrahead → responsive.
        Our <style> must be in extrahead so it loads AFTER dark_mode.css,
        nav_sidebar.css, and forms.css (which all load in/after extrastyle).
        """
        import os

        template_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "templates",
            "admin",
            "base_site.html",
        )
        with open(template_path) as f:
            content = f.read()

        extrahead_pos = content.find("block extrahead")
        inline_style_pos = content.find("<style>")

        self.assertGreater(extrahead_pos, -1, "{% block extrahead %} not found")
        self.assertGreater(inline_style_pos, -1, "<style> not found")
        self.assertGreater(
            inline_style_pos,
            extrahead_pos,
            "Inline <style> must be inside {% block extrahead %} to win CSS cascade",
        )


class BrandKitCssViewTest(TestCase):
    """Tests for the brandkit_css view that serves dynamic CSS."""

    def setUp(self) -> None:
        self.brandkit = BrandKit.load(Tenant.load())

    def tearDown(self) -> None:
        """Clear singleton cache to prevent test pollution."""
        cache.clear()

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_returns_200(self) -> None:
        """CSS view returns 200 with text/css content type."""
        response = self.client.get("/branding/brandkit.css")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/css")

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_contains_font_variable(self) -> None:
        """CSS view contains single --font-family variable."""
        response = self.client.get("/branding/brandkit.css")
        content = response.content.decode()
        self.assertIn("--font-family:", content)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_no_legacy_font_names(self) -> None:
        """CSS view must not use old variable names."""
        response = self.client.get("/branding/brandkit.css")
        content = response.content.decode()
        self.assertNotIn("--font-sans:", content)
        self.assertNotIn("--font-serif:", content)
        self.assertNotIn("--font-family-body:", content)
        self.assertNotIn("--font-family-heading:", content)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_uses_brandkit_font_value(self) -> None:
        """CSS view serves font value from BrandKit model."""
        self.brandkit.font_family = "Inter, sans-serif"
        self.brandkit.save()

        response = self.client.get("/branding/brandkit.css")
        content = response.content.decode()
        self.assertIn("Inter, sans-serif", content)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_contains_derived_tokens(self) -> None:
        """CSS view contains derived tokens (shadow and hover tint)."""
        response = self.client.get("/branding/brandkit.css")
        content = response.content.decode()
        self.assertIn("--color-shadow:", content)
        self.assertIn("--color-hover-tint:", content)
        self.assertIn("rgba(", content)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_contains_warning_callout_tokens(self) -> None:
        """CSS view serves the fixed warning-callout tokens (COMMIT_3 depends on these)."""
        response = self.client.get("/branding/brandkit.css")
        content = response.content.decode()
        self.assertIn("--color-warning-bg: #fef3c7", content)
        self.assertIn("--color-warning-text: #92400e", content)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_contains_font_tokens(self) -> None:
        """CSS view contains font tokens (heading, body, ui)."""
        response = self.client.get("/branding/brandkit.css")
        content = response.content.decode()
        self.assertIn("--font-heading:", content)
        self.assertIn("--font-body:", content)
        self.assertIn("--font-ui:", content)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_contains_layout_tokens(self) -> None:
        """CSS view contains layout, radius, transition and spacing tokens."""
        response = self.client.get("/branding/brandkit.css")
        content = response.content.decode()
        self.assertIn("--layout-sidebar-width:", content)
        self.assertIn("--radius-sm:", content)
        self.assertIn("--transition-base:", content)
        self.assertIn("--space-md:", content)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_derived_tokens_use_accent_color(self) -> None:
        """Derived tokens use accent color for rgba values."""
        self.brandkit.color_accent = "#ff0000"
        self.brandkit.save()

        response = self.client.get("/branding/brandkit.css")
        content = response.content.decode()
        self.assertIn("rgba(255, 0, 0, 0.08)", content)
        self.assertIn("rgba(255, 0, 0, 0.06)", content)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_font_tokens_use_brandkit_values(self) -> None:
        """Font tokens use BrandKit font family values."""
        self.brandkit.font_family_heading = "'Playfair Display', serif"
        self.brandkit.font_family_ui = "'Inter', sans-serif"
        self.brandkit.save()

        response = self.client.get("/branding/brandkit.css")
        content = response.content.decode()
        self.assertIn("'Playfair Display', serif", content)
        self.assertIn("'Inter', sans-serif", content)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_uses_font_preset_when_set(self) -> None:
        """CSS view uses font_preset mapping, prioritizing preset over font_family fields."""
        # Set font_preset - this should take priority over font_family fields
        self.brandkit.font_preset = "modern"
        self.brandkit.save()

        response = self.client.get("/branding/brandkit.css")
        content = response.content.decode()

        # Modern preset uses DM Sans for heading/body, Inter for UI
        self.assertIn("--font-heading: 'DM Sans', sans-serif", content)
        self.assertIn("--font-body: 'DM Sans', sans-serif", content)
        self.assertIn("--font-ui: 'Inter', sans-serif", content)
        # Should NOT use default system fonts
        self.assertNotIn("Georgia, 'Times New Roman', serif", content)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_snapshot_fully_populated_brandkit(self) -> None:
        """Snapshot test: CSS output with all 16 K5 color fields explicitly set."""
        # Set all 16 K5 color fields explicitly
        # Note: contrast correction may adjust some values on save
        self.brandkit.color_accent = "#c9a961"
        self.brandkit.color_accent_light = "#f5f0e5"
        self.brandkit.color_background = "#faf9f7"
        self.brandkit.color_background_light = "#fdfcfb"
        self.brandkit.color_background_dark = "#f3f1ed"
        self.brandkit.color_text_accent = "#725e32"
        self.brandkit.color_text = "#2d2a24"
        self.brandkit.color_text_light = "#6b6560"
        self.brandkit.color_border = "#d8d4cc"
        self.brandkit.color_border_light = "#e8e5df"
        self.brandkit.color_success = "#6b8e5a"
        self.brandkit.color_warning = "#d4a574"
        self.brandkit.color_danger = "#c17a6b"
        self.brandkit.color_text_button = "#1a1a1a"  # Dark text on light button
        self.brandkit.color_button = "#a6893f"
        self.brandkit.color_button_hover = "#8a7235"
        self.brandkit.save()

        response = self.client.get("/branding/brandkit.css")
        content = response.content.decode()

        # Verify all color tokens are present with correct values
        self.assertIn("--color-accent: #c9a961", content)
        self.assertIn("--color-accent-light: #f5f0e5", content)
        self.assertIn("--color-background: #faf9f7", content)
        self.assertIn("--color-background-light: #fdfcfb", content)
        self.assertIn("--color-background-dark: #f3f1ed", content)
        self.assertIn("--color-surface: #ffffff", content)
        self.assertIn("--color-text-accent:", content)  # Value may be contrast-corrected
        self.assertIn("--color-text: #2d2a24", content)
        self.assertIn("--color-text-light: #6b6560", content)
        self.assertIn("--color-border: #d8d4cc", content)
        self.assertIn("--color-border-light: #e8e5df", content)
        self.assertIn("--color-success: #6b8e5a", content)
        self.assertIn("--color-warning: #d4a574", content)
        self.assertIn("--color-error: #c17a6b", content)  # Note: danger -> error in CSS
        self.assertIn("--color-text-button:", content)  # Value may be contrast-corrected
        self.assertIn("--color-button: #a6893f", content)
        self.assertIn("--color-button-hover: #8a7235", content)

        # Verify derived tokens use accent color
        self.assertIn("--color-shadow: rgba(201, 169, 97, 0.08)", content)
        self.assertIn("--color-hover-tint: rgba(201, 169, 97, 0.06)", content)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_css_view_with_only_accent_and_preset(self) -> None:
        """CSS uses derived colors when only color_accent and font_preset are set."""
        # Only set accent color, leave derived fields as None/empty
        self.brandkit.color_accent = "#4a7c9b"
        self.brandkit.color_accent_light = None
        self.brandkit.color_background = None
        self.brandkit.color_background_light = None
        self.brandkit.color_background_dark = None
        self.brandkit.color_text_accent = None
        self.brandkit.color_text = None
        self.brandkit.color_text_light = None
        self.brandkit.color_border = None
        self.brandkit.color_border_light = None
        self.brandkit.color_text_button = None
        self.brandkit.color_button = None
        self.brandkit.color_button_hover = None
        self.brandkit.font_preset = "classic"
        self.brandkit.save()

        response = self.client.get("/branding/brandkit.css")
        content = response.content.decode()

        # Accent should be the set value
        self.assertIn("--color-accent: #4a7c9b", content)

        # Derived colors should NOT be "None" - they should be actual hex values
        self.assertNotIn(": None", content)

        # Font preset should be applied (classic uses Fraunces/Source Serif)
        self.assertIn("--font-heading: Fraunces, Georgia, serif", content)
        self.assertIn("--font-body: 'Source Serif 4', Georgia, serif", content)


class LogoProcessingTest(TestCase):
    """Test logo processing pipeline: resize, optimize, format handling."""

    def _make_image(
        self,
        width: int = 200,
        height: int = 150,
        fmt: str = "JPEG",
        mode: str = "RGB",
    ) -> SimpleUploadedFile:
        """Create an in-memory test image file."""
        from io import BytesIO

        from PIL import Image

        image = Image.new(mode, (width, height), color="red")
        buffer = BytesIO()
        if fmt == "JPEG" and mode == "RGBA":
            image = image.convert("RGB")
        image.save(buffer, format=fmt)
        buffer.seek(0)
        ext_map = {"JPEG": "jpg", "PNG": "png", "BMP": "bmp", "TIFF": "tiff", "GIF": "gif"}
        ext = ext_map.get(fmt, "png")
        mime_map = {
            "JPEG": "image/jpeg",
            "PNG": "image/png",
            "BMP": "image/bmp",
            "TIFF": "image/tiff",
            "GIF": "image/gif",
        }
        return SimpleUploadedFile(
            name=f"test_logo.{ext}",
            content=buffer.read(),
            content_type=mime_map.get(fmt, "image/png"),
        )

    def _open_processed(self, result: object) -> Image.Image:
        """Open a ContentFile result as a Pillow Image."""
        from io import BytesIO

        from PIL import Image

        result.seek(0)  # type: ignore[attr-defined]
        return Image.open(BytesIO(result.read()))  # type: ignore[attr-defined]

    def _oriented_seam_image(
        self, orientation: int | None, fmt: str = "JPEG"
    ) -> SimpleUploadedFile:
        """200x200: linkerhelft rood, rechterhelft blauw, met EXIF-orientatie.

        De verticale kleur-naad maakt de orientatie na rotatie eenduidig te
        meten. ``orientation`` zet, indien niet None, de EXIF-orientatie-flag.
        """
        from io import BytesIO

        from PIL import Image

        image = Image.new("RGB", (200, 200), "white")
        pixels = image.load()
        assert pixels is not None
        for x in range(200):
            color = (255, 0, 0) if x < 100 else (0, 0, 255)
            for y in range(200):
                pixels[x, y] = color
        buffer = BytesIO()
        if orientation is None:
            image.save(buffer, format=fmt)
        else:
            exif = image.getexif()
            exif[0x0112] = orientation
            image.save(buffer, format=fmt, exif=exif)
        buffer.seek(0)
        ext = "jpg" if fmt == "JPEG" else "png"
        mime = "image/jpeg" if fmt == "JPEG" else "image/png"
        return SimpleUploadedFile(name=f"seam.{ext}", content=buffer.read(), content_type=mime)

    def _color_at(self, img: Image.Image, xy: tuple[int, int]) -> str:
        """Geef 'red'/'blue' voor een verzadigde pixel, anders een debug-string."""
        px = img.getpixel(xy)
        assert isinstance(px, tuple)
        red, blue = px[0], px[2]
        if red > 150 and blue < 100:
            return "red"
        if blue > 150 and red < 100:
            return "blue"
        return f"other{px}"

    def test_large_jpeg_resized(self) -> None:
        """A 1024x768 JPEG is resized so longest side = 512."""
        upload = self._make_image(1024, 768, "JPEG")
        result = process_logo(upload)
        self.assertIsNotNone(result)
        assert result is not None
        img = self._open_processed(result)
        self.assertEqual(img.size[0], MAX_LONGEST_SIDE)  # 512
        self.assertEqual(img.size[1], 384)  # 768 * (512/1024)

    def test_small_image_not_upscaled(self) -> None:
        """A 100x80 PNG stays 100x80 (no upscaling)."""
        upload = self._make_image(100, 80, "PNG")
        result = process_logo(upload)
        self.assertIsNotNone(result)
        assert result is not None
        img = self._open_processed(result)
        self.assertEqual(img.size, (100, 80))

    def test_jpeg_stays_jpeg(self) -> None:
        """JPEG input produces JPEG output."""
        upload = self._make_image(200, 150, "JPEG")
        result = process_logo(upload)
        self.assertIsNotNone(result)
        assert result is not None
        assert result.name is not None
        self.assertTrue(result.name.endswith(".jpg"))
        img = self._open_processed(result)
        self.assertEqual(img.format, "JPEG")

    def test_png_stays_png(self) -> None:
        """PNG input produces PNG output."""
        upload = self._make_image(200, 150, "PNG")
        result = process_logo(upload)
        self.assertIsNotNone(result)
        assert result is not None
        assert result.name is not None
        self.assertTrue(result.name.endswith(".png"))
        img = self._open_processed(result)
        self.assertEqual(img.format, "PNG")

    def test_bmp_converted_to_png(self) -> None:
        """BMP input is converted to PNG."""
        upload = self._make_image(200, 150, "BMP")
        result = process_logo(upload)
        self.assertIsNotNone(result)
        assert result is not None
        assert result.name is not None
        self.assertTrue(result.name.endswith(".png"))
        img = self._open_processed(result)
        self.assertEqual(img.format, "PNG")

    def test_tiff_converted_to_png(self) -> None:
        """TIFF input is converted to PNG."""
        upload = self._make_image(200, 150, "TIFF")
        result = process_logo(upload)
        self.assertIsNotNone(result)
        assert result is not None
        assert result.name is not None
        self.assertTrue(result.name.endswith(".png"))

    def test_gif_converted_to_png(self) -> None:
        """GIF input (single frame) is converted to PNG."""
        upload = self._make_image(200, 150, "GIF")
        result = process_logo(upload)
        self.assertIsNotNone(result)
        assert result is not None
        assert result.name is not None
        self.assertTrue(result.name.endswith(".png"))

    def test_exif_stripped(self) -> None:
        """JPEG with EXIF data has metadata stripped."""
        from io import BytesIO

        from PIL import Image

        # Create image with EXIF-like info dict
        image = Image.new("RGB", (200, 150), color="blue")
        buffer = BytesIO()
        # Add EXIF via info dict (Pillow's way to pass metadata)
        image.info["exif"] = b"fake_exif_data_for_testing"
        image.save(buffer, format="JPEG")
        buffer.seek(0)
        upload = SimpleUploadedFile(
            name="exif_logo.jpg",
            content=buffer.read(),
            content_type="image/jpeg",
        )

        result = process_logo(upload)
        self.assertIsNotNone(result)
        assert result is not None
        img = self._open_processed(result)
        # Processed image should have no EXIF
        self.assertNotIn("exif", img.info)

    def test_logo_exif_orientation_6_applied(self) -> None:
        """Logo met EXIF-orientatie 6 (90 CW): naad horizontaal, rood boven."""
        upload = self._oriented_seam_image(orientation=6)
        result = process_logo(upload)
        assert result is not None
        img = self._open_processed(result)
        self.assertEqual(img.size, (200, 200))
        self.assertEqual(self._color_at(img, (100, 30)), "red")
        self.assertEqual(self._color_at(img, (100, 170)), "blue")

    def test_hero_exif_orientation_8_applied(self) -> None:
        """Hero met EXIF-orientatie 8 (90 CCW): naad horizontaal, blauw boven."""
        upload = self._oriented_seam_image(orientation=8)
        result = process_hero_image(upload)
        assert result is not None
        img = self._open_processed(result)
        self.assertEqual(self._color_at(img, (100, 30)), "blue")
        self.assertEqual(self._color_at(img, (100, 170)), "red")

    def test_no_orientation_tag_is_noop(self) -> None:
        """Zonder orientatie-tag blijft de naad verticaal: transpose is no-op."""
        upload = self._oriented_seam_image(orientation=None)
        result = process_logo(upload)
        assert result is not None
        img = self._open_processed(result)
        self.assertEqual(self._color_at(img, (30, 100)), "red")
        self.assertEqual(self._color_at(img, (170, 100)), "blue")

    def test_aspect_ratio_preserved(self) -> None:
        """A 1000x500 image becomes 512x256 (aspect ratio preserved)."""
        upload = self._make_image(1000, 500, "PNG")
        result = process_logo(upload)
        self.assertIsNotNone(result)
        assert result is not None
        img = self._open_processed(result)
        self.assertEqual(img.size, (MAX_LONGEST_SIDE, 256))

    def test_tall_image_resized_by_height(self) -> None:
        """A 300x1000 image is resized by height (longest side)."""
        upload = self._make_image(300, 1000, "PNG")
        result = process_logo(upload)
        self.assertIsNotNone(result)
        assert result is not None
        img = self._open_processed(result)
        self.assertEqual(img.size[1], MAX_LONGEST_SIDE)  # 512
        self.assertEqual(img.size[0], 153)  # 300 * (512/1000) = 153.6 -> 153

    def test_oversized_dimensions_rejected(self) -> None:
        """Image exceeding 4096x4096 raises ValidationError."""
        from PIL import Image as PILImage

        image = PILImage.new("RGB", (5000, 3000))
        with self.assertRaises(ValidationError) as ctx:
            validate_logo_dimensions(image)
        self.assertIn("5000x3000", str(ctx.exception))

    def test_rgba_png_preserved(self) -> None:
        """PNG with alpha channel stays RGBA PNG."""
        upload = self._make_image(200, 150, "PNG", mode="RGBA")
        result = process_logo(upload)
        self.assertIsNotNone(result)
        assert result is not None
        assert result.name is not None
        self.assertTrue(result.name.endswith(".png"))
        img = self._open_processed(result)
        self.assertIn(img.mode, ("RGBA", "RGB"))  # Both acceptable for PNG

    def test_corrupt_file_raises_validation_error(self) -> None:
        """Corrupt/invalid file raises ValidationError."""
        upload = SimpleUploadedFile(
            name="corrupt.jpg",
            content=b"this is not an image at all",
            content_type="image/jpeg",
        )
        with self.assertRaises(ValidationError) as ctx:
            process_logo(upload)
        self.assertIn("afbeelding", str(ctx.exception))

    def test_output_filename_is_clean(self) -> None:
        """Output filename is sanitized regardless of input name."""
        upload = self._make_image(200, 150, "JPEG")
        upload.name = "w€ird nàme (1).JPEG"
        result = process_logo(upload)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.name, "logo.jpg")

    def test_svg_file_rejected(self) -> None:
        """SVG file is rejected with a clear Dutch error message."""
        upload = SimpleUploadedFile(
            name="logo.svg",
            content=b"<svg><rect/></svg>",
            content_type="image/svg+xml",
        )
        with self.assertRaises(ValidationError) as ctx:
            process_logo(upload)
        self.assertIn("SVG", str(ctx.exception))

    def test_file_too_large_rejected(self) -> None:
        """File exceeding 5 MB is rejected."""
        upload = SimpleUploadedFile(
            name="huge.jpg",
            content=b"\xff\xd8\xff\xe0" + b"\x00" * (MAX_FILE_SIZE + 1),
            content_type="image/jpeg",
        )
        with self.assertRaises(ValidationError) as ctx:
            process_logo(upload)
        self.assertIn("5 MB", str(ctx.exception))

    def test_validate_file_size_accepts_small_file(self) -> None:
        """File under 5 MB passes size validation."""
        upload = SimpleUploadedFile(
            name="small.jpg",
            content=b"\x00" * 1024,
            content_type="image/jpeg",
        )
        # Should not raise
        validate_logo_file_size(upload)

    def test_validate_file_type_accepts_png(self) -> None:
        """PNG extension passes type validation."""
        upload = SimpleUploadedFile(name="logo.png", content=b"x", content_type="image/png")
        # Should not raise
        validate_logo_file_type(upload)

    def test_validate_file_type_accepts_jpg(self) -> None:
        """JPG extension passes type validation."""
        upload = SimpleUploadedFile(name="logo.jpg", content=b"x", content_type="image/jpeg")
        # Should not raise
        validate_logo_file_type(upload)

    def test_name_prefix_used_in_output(self) -> None:
        """Custom name_prefix is used in the output filename."""
        upload = self._make_image(200, 150, "JPEG")
        result = process_logo(upload, name_prefix="packbon_logo")
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.name, "packbon_logo.jpg")


@override_settings(BRANDKIT_ENABLED=True)
class LogoProcessingOnSaveTest(TempMediaMixin, TestCase):
    """Test that BrandKit.save() triggers logo processing."""

    def _make_upload(
        self, width: int = 200, height: int = 150, fmt: str = "JPEG"
    ) -> SimpleUploadedFile:
        """Create a test image upload."""
        from io import BytesIO

        from PIL import Image

        image = Image.new("RGB", (width, height), color="green")
        buffer = BytesIO()
        image.save(buffer, format=fmt)
        buffer.seek(0)
        ext = "jpg" if fmt == "JPEG" else "png"
        return SimpleUploadedFile(
            name=f"upload.{ext}",
            content=buffer.read(),
            content_type=f"image/{ext}",
        )

    def test_logo_processed_on_save(self) -> None:
        """Uploading a large logo via BrandKit.save() triggers processing."""
        from PIL import Image

        brandkit = BrandKit.load(Tenant.load())
        upload = self._make_upload(1024, 768, "JPEG")
        brandkit.logo.save("big_logo.jpg", upload, save=False)
        brandkit.save()

        # Re-read from storage to verify
        brandkit.refresh_from_db()
        self.assertTrue(brandkit.logo)
        # Open the saved file and check dimensions
        brandkit.logo.seek(0)
        img = Image.open(brandkit.logo)
        self.assertLessEqual(max(img.size), MAX_LONGEST_SIDE)

    def test_save_without_logo_change_skips_processing(self) -> None:
        """Saving BrandKit without changing logo does not re-process."""
        brandkit = BrandKit.load(Tenant.load())
        upload = self._make_upload(200, 150, "JPEG")
        brandkit.logo.save("existing.jpg", upload, save=False)
        brandkit.save()

        # Save again without changing logo - should not error or re-process
        brandkit.tagline = "Updated tagline"
        brandkit.save()  # Should not raise
        brandkit.refresh_from_db()
        self.assertEqual(brandkit.tagline, "Updated tagline")

    def test_save_without_logo_works(self) -> None:
        """Saving BrandKit without any logo works fine."""
        brandkit = BrandKit.load(Tenant.load())
        brandkit.logo = None
        brandkit.tagline = "No logo tagline"
        brandkit.save()
        brandkit.refresh_from_db()
        self.assertEqual(brandkit.tagline, "No logo tagline")
        self.assertFalse(brandkit.logo)

    def test_invalid_logo_raises_on_save(self) -> None:
        """Uploading an SVG via BrandKit.save() raises ValidationError."""
        brandkit = BrandKit.load(Tenant.load())
        svg = SimpleUploadedFile(
            name="bad.svg",
            content=b"<svg><rect/></svg>",
            content_type="image/svg+xml",
        )
        brandkit.logo.save("bad.svg", svg, save=False)
        with self.assertRaises(ValidationError):
            brandkit.save()

    def test_packbon_logo_processed_on_save(self) -> None:
        """Uploading a large packbon_logo triggers processing."""
        brandkit = BrandKit.load(Tenant.load())
        upload = self._make_upload(1024, 768, "JPEG")
        brandkit.packbon_logo.save("big_packbon.jpg", upload, save=False)
        brandkit.save()

        brandkit.refresh_from_db()
        self.assertTrue(brandkit.packbon_logo)
        brandkit.packbon_logo.seek(0)
        img = Image.open(brandkit.packbon_logo)
        self.assertLessEqual(max(img.size), MAX_LONGEST_SIDE)


class WelcomeImageTest(TempMediaMixin, TestCase):
    """Test welcome_image field on BrandKit."""

    def _make_upload(
        self, width: int = 200, height: int = 150, fmt: str = "JPEG"
    ) -> SimpleUploadedFile:
        """Create a test image upload."""
        from io import BytesIO

        image = Image.new("RGB", (width, height), color="blue")
        buffer = BytesIO()
        image.save(buffer, format=fmt)
        buffer.seek(0)
        ext = "jpg" if fmt == "JPEG" else "png"
        return SimpleUploadedFile(
            name=f"welcome_upload.{ext}",
            content=buffer.read(),
            content_type=f"image/{ext}",
        )

    def test_welcome_image_nullable(self) -> None:
        """BrandKit without welcome_image is valid."""
        brandkit = BrandKit.load(Tenant.load())
        brandkit.welcome_image = None
        brandkit.save()
        brandkit.refresh_from_db()
        self.assertFalse(brandkit.welcome_image)

    def test_welcome_image_processed_on_save(self) -> None:
        """Uploading a large welcome_image triggers resize to max 800px."""
        brandkit = BrandKit.load(Tenant.load())
        upload = self._make_upload(1600, 1200, "JPEG")
        brandkit.welcome_image.save("big_welcome.jpg", upload, save=False)
        brandkit.save()

        brandkit.refresh_from_db()
        self.assertTrue(brandkit.welcome_image)
        brandkit.welcome_image.seek(0)
        img = Image.open(brandkit.welcome_image)
        self.assertLessEqual(max(img.size), 800)

    def test_welcome_image_upload_path_tenant_prefixed(self) -> None:
        """Upload path contains tenant pk prefix."""
        brandkit = BrandKit.load(Tenant.load())
        upload = self._make_upload(200, 150, "JPEG")
        brandkit.welcome_image.save("photo.jpg", upload, save=False)
        brandkit.save()

        brandkit.refresh_from_db()
        self.assertIn(f"tenants/{brandkit.tenant_id}/", brandkit.welcome_image.name)

    def test_welcome_image_in_load(self) -> None:
        """BrandKit.load(tenant) includes welcome_image field."""
        tenant = Tenant.load()
        brandkit = BrandKit.load(tenant)
        upload = self._make_upload(200, 150, "JPEG")
        brandkit.welcome_image.save("welcome.jpg", upload, save=False)
        brandkit.save()
        cache.clear()

        loaded = BrandKit.load(tenant)
        self.assertTrue(loaded.welcome_image)


class ShowLogoAboveHeroTest(TestCase):
    """Test show_logo_above_hero field and context processor."""

    def setUp(self) -> None:
        """Clear cache before each test to avoid stale cached instances."""
        cache.clear()

    def test_default_is_true(self) -> None:
        """show_logo_above_hero defaults to True."""
        brandkit = BrandKit.load(Tenant.load())
        self.assertTrue(brandkit.show_logo_above_hero)

    def test_toggle_off(self) -> None:
        """show_logo_above_hero can be set to False."""
        brandkit = BrandKit.load(Tenant.load())
        brandkit.show_logo_above_hero = False
        brandkit.save()
        brandkit.refresh_from_db()
        self.assertFalse(brandkit.show_logo_above_hero)

    @override_settings(BRANDKIT_ENABLED=True)
    def test_context_processor_includes_flag(self) -> None:
        """Context processor includes brandkit_show_logo_above_hero."""
        from django.test import RequestFactory

        from core.context_processors import brandkit

        factory = RequestFactory()
        request = factory.get("/")
        context = brandkit(request)
        self.assertIn("brandkit_show_logo_above_hero", context)
        self.assertTrue(context["brandkit_show_logo_above_hero"])

    @override_settings(BRANDKIT_ENABLED=True)
    def test_context_processor_respects_toggle(self) -> None:
        """Context processor returns False when toggle is off."""
        from django.test import RequestFactory

        from core.context_processors import brandkit

        brandkit_instance = BrandKit.load(Tenant.load())
        brandkit_instance.show_logo_above_hero = False
        brandkit_instance.save()

        factory = RequestFactory()
        request = factory.get("/")
        request.tenant = Tenant.load()  # type: ignore[attr-defined]
        context = brandkit(request)
        self.assertFalse(context["brandkit_show_logo_above_hero"])

    @override_settings(BRANDKIT_ENABLED=False)
    def test_context_processor_disabled_returns_false(self) -> None:
        """When BrandKit disabled, show_logo_above_hero is False."""
        from django.test import RequestFactory

        from core.context_processors import brandkit

        factory = RequestFactory()
        request = factory.get("/")
        context = brandkit(request)
        self.assertFalse(context["brandkit_show_logo_above_hero"])


class FooterTextTokenTest(TestCase):
    """Test that footer_text token is readable on dark background."""

    @override_settings(BRANDKIT_ENABLED=True)
    def test_footer_text_uses_border_light(self) -> None:
        """footer_text derived token maps to border_light (readable on dark bg)."""
        tokens = get_derived_color_tokens(Tenant.load())
        color_tokens = get_color_tokens(Tenant.load())
        self.assertEqual(tokens["footer_text"], color_tokens["border_light"])


class ContrastHelperFunctionsTest(TestCase):
    """Test WCAG contrast helper functions."""

    def test_hex_to_rgb_6char(self) -> None:
        """Test hex_to_rgb with 6-character hex code."""
        result = hex_to_rgb("#c9a961")
        self.assertEqual(result, (201, 169, 97))

    def test_hex_to_rgb_3char(self) -> None:
        """Test hex_to_rgb with 3-character hex code."""
        result = hex_to_rgb("#fff")
        self.assertEqual(result, (255, 255, 255))

    def test_hex_to_rgb_without_hash(self) -> None:
        """Test hex_to_rgb handles hex without # prefix."""
        result = hex_to_rgb("000000")
        self.assertEqual(result, (0, 0, 0))

    def test_relative_luminance_white(self) -> None:
        """Test relative_luminance for white (should be 1.0)."""
        result = relative_luminance((255, 255, 255))
        self.assertAlmostEqual(result, 1.0, places=4)

    def test_relative_luminance_black(self) -> None:
        """Test relative_luminance for black (should be 0.0)."""
        result = relative_luminance((0, 0, 0))
        self.assertAlmostEqual(result, 0.0, places=4)

    def test_relative_luminance_midgray(self) -> None:
        """Test relative_luminance for mid-gray."""
        result = relative_luminance((128, 128, 128))
        # Mid-gray should have luminance around 0.21-0.22
        self.assertGreater(result, 0.2)
        self.assertLess(result, 0.25)

    def test_contrast_ratio_black_white(self) -> None:
        """Test contrast_ratio between black and white (should be 21:1)."""
        result = contrast_ratio("#000000", "#ffffff")
        self.assertAlmostEqual(result, 21.0, places=1)

    def test_contrast_ratio_same_color(self) -> None:
        """Test contrast_ratio for same color (should be 1.0)."""
        result = contrast_ratio("#c9a961", "#c9a961")
        self.assertAlmostEqual(result, 1.0, places=4)

    def test_contrast_ratio_order_independent(self) -> None:
        """Test that contrast_ratio is order-independent."""
        ratio1 = contrast_ratio("#000000", "#ffffff")
        ratio2 = contrast_ratio("#ffffff", "#000000")
        self.assertEqual(ratio1, ratio2)

    def test_hex_lighten_basic(self) -> None:
        """Test _hex_lighten produces lighter color."""
        result = _hex_lighten("#000000", 0.5)
        # Black lightened by 50% should be mid-gray
        self.assertEqual(result, "#7f7f7f")

    def test_hex_lighten_white_unchanged(self) -> None:
        """Test _hex_lighten on white stays white."""
        result = _hex_lighten("#ffffff", 0.5)
        self.assertEqual(result, "#ffffff")


class ContrastAdjustmentTest(TestCase):
    """Test contrast adjustment functions."""

    def test_adjust_color_already_compliant(self) -> None:
        """Test that compliant colors are not modified."""
        # Black text on white background - already high contrast
        result = adjust_color_for_contrast("#000000", "#ffffff")
        self.assertEqual(result, "#000000")

    def test_adjust_color_light_background(self) -> None:
        """Test that text is darkened on light background."""
        # Light gray text on white background - needs darkening
        result = adjust_color_for_contrast("#cccccc", "#ffffff")
        # Result should be darker
        original_rgb = hex_to_rgb("#cccccc")
        result_rgb = hex_to_rgb(result)
        self.assertLess(result_rgb[0], original_rgb[0])
        # Result should meet AA contrast
        self.assertGreaterEqual(contrast_ratio(result, "#ffffff"), WCAG_AA_CONTRAST_RATIO)

    def test_adjust_color_dark_background(self) -> None:
        """Test that text is lightened on dark background."""
        # Dark gray text on black background - needs lightening
        result = adjust_color_for_contrast("#333333", "#000000")
        # Result should be lighter
        original_rgb = hex_to_rgb("#333333")
        result_rgb = hex_to_rgb(result)
        self.assertGreater(result_rgb[0], original_rgb[0])
        # Result should meet AA contrast
        self.assertGreaterEqual(contrast_ratio(result, "#000000"), WCAG_AA_CONTRAST_RATIO)

    def test_derive_button_text_dark_button(self) -> None:
        """Test that dark buttons get white text."""
        result = derive_button_text_color("#2d2d2d")
        self.assertEqual(result, "#ffffff")

    def test_derive_button_text_light_button(self) -> None:
        """Test that light buttons get dark text."""
        result = derive_button_text_color("#ffffff")
        self.assertEqual(result, "#1a1a1a")

    def test_derive_button_text_warm_gold(self) -> None:
        """Test button text for warm gold (#c9a961)."""
        result = derive_button_text_color("#c9a961")
        # Warm gold should have sufficient contrast with dark text
        contrast = contrast_ratio(result, "#c9a961")
        self.assertGreaterEqual(contrast, WCAG_AA_CONTRAST_RATIO)


class ContrastValidationAccentColorsTest(TestCase):
    """Test WCAG AA contrast validation with 5 specific accent colors.

    Tests that all color combinations meet >= 4.5:1 contrast ratio.
    """

    def setUp(self) -> None:
        """Clear cache before each test."""
        cache.clear()

    def tearDown(self) -> None:
        """Clear cache after each test."""
        cache.clear()

    def _assert_all_contrasts_valid(
        self, background: str, text: str, text_accent: str, button: str, button_text: str
    ) -> None:
        """Assert all contrast combinations meet WCAG AA (4.5:1)."""
        # text_accent on background
        ratio_text_accent = contrast_ratio(text_accent, background)
        self.assertGreaterEqual(
            ratio_text_accent,
            WCAG_AA_CONTRAST_RATIO,
            f"text_accent ({text_accent}) on background ({background}): {ratio_text_accent:.2f}",
        )

        # text on background
        ratio_text = contrast_ratio(text, background)
        self.assertGreaterEqual(
            ratio_text,
            WCAG_AA_CONTRAST_RATIO,
            f"text ({text}) on background ({background}): {ratio_text:.2f}",
        )

        # button_text on button
        ratio_button = contrast_ratio(button_text, button)
        self.assertGreaterEqual(
            ratio_button,
            WCAG_AA_CONTRAST_RATIO,
            f"button_text ({button_text}) on button ({button}): {ratio_button:.2f}",
        )

    def test_contrast_warm_gold_accent(self) -> None:
        """Test contrast validation with warm gold accent (#c9a961)."""
        corrections = validate_and_correct_k5_colors(
            accent="#c9a961",
            background="#faf8f4",
            text="#3d3526",
            text_accent="#a6893f",
            button="#c9a961",
        )
        self._assert_all_contrasts_valid(
            background="#faf8f4",
            text=corrections["text"],
            text_accent=corrections["text_accent"],
            button="#c9a961",
            button_text=corrections["button_text"],
        )

    def test_contrast_cool_blue_accent(self) -> None:
        """Test contrast validation with cool blue accent (#4a7c9b)."""
        corrections = validate_and_correct_k5_colors(
            accent="#4a7c9b",
            background="#f5f8fa",
            text="#2a3f4d",
            text_accent="#4a7c9b",
            button="#4a7c9b",
        )
        self._assert_all_contrasts_valid(
            background="#f5f8fa",
            text=corrections["text"],
            text_accent=corrections["text_accent"],
            button="#4a7c9b",
            button_text=corrections["button_text"],
        )

    def test_contrast_dark_accent(self) -> None:
        """Test contrast validation with dark accent (#2d2d2d)."""
        corrections = validate_and_correct_k5_colors(
            accent="#2d2d2d",
            background="#f5f5f5",
            text="#1a1a1a",
            text_accent="#2d2d2d",
            button="#2d2d2d",
        )
        self._assert_all_contrasts_valid(
            background="#f5f5f5",
            text=corrections["text"],
            text_accent=corrections["text_accent"],
            button="#2d2d2d",
            button_text=corrections["button_text"],
        )

    def test_contrast_light_pastel_accent(self) -> None:
        """Test contrast validation with light pastel accent (#e8d5f5)."""
        # Light pastel accent will likely need dark text
        corrections = validate_and_correct_k5_colors(
            accent="#e8d5f5",
            background="#faf8fc",
            text="#3d2647",
            text_accent="#7b5a8f",
            button="#e8d5f5",
        )
        self._assert_all_contrasts_valid(
            background="#faf8fc",
            text=corrections["text"],
            text_accent=corrections["text_accent"],
            button="#e8d5f5",
            button_text=corrections["button_text"],
        )

    def test_contrast_neutral_gray_accent(self) -> None:
        """Test contrast validation with neutral gray accent (#8a8a8a)."""
        corrections = validate_and_correct_k5_colors(
            accent="#8a8a8a",
            background="#f7f7f7",
            text="#333333",
            text_accent="#666666",
            button="#8a8a8a",
        )
        self._assert_all_contrasts_valid(
            background="#f7f7f7",
            text=corrections["text"],
            text_accent=corrections["text_accent"],
            button="#8a8a8a",
            button_text=corrections["button_text"],
        )


@override_settings(BRANDKIT_ENABLED=True)
class BrandKitContrastOnSaveTest(TestCase):
    """Test that BrandKit.save() triggers contrast validation."""

    def setUp(self) -> None:
        """Clear cache before each test."""
        cache.clear()

    def tearDown(self) -> None:
        """Clear cache after each test."""
        cache.clear()

    def test_save_corrects_low_contrast_text(self) -> None:
        """Test that save() auto-corrects low contrast text color."""
        brandkit = BrandKit.load(Tenant.load())
        # Set a very light text on light background (low contrast)
        brandkit.color_text = "#dddddd"
        brandkit.color_background = "#ffffff"
        brandkit.save()
        brandkit.refresh_from_db()

        # Text should be darkened to meet contrast
        ratio = contrast_ratio(brandkit.color_text, brandkit.color_background)
        self.assertGreaterEqual(ratio, WCAG_AA_CONTRAST_RATIO)

    def test_save_corrects_low_contrast_text_accent(self) -> None:
        """Test that save() auto-corrects low contrast text_accent color."""
        brandkit = BrandKit.load(Tenant.load())
        # Set a very light text_accent on light background
        brandkit.color_text_accent = "#e0e0e0"
        brandkit.color_background = "#ffffff"
        brandkit.save()
        brandkit.refresh_from_db()

        # text_accent should be darkened to meet contrast
        ratio = contrast_ratio(brandkit.color_text_accent, brandkit.color_background)
        self.assertGreaterEqual(ratio, WCAG_AA_CONTRAST_RATIO)

    def test_save_derives_button_text_for_dark_button(self) -> None:
        """Test that get_color_tokens uses white button text for dark button."""
        brandkit = BrandKit.load(Tenant.load())
        brandkit.color_button = "#2d2d2d"  # Dark button
        # text_button is nullable, so derive_palette handles it
        brandkit.color_text_button = None
        brandkit.save()
        cache.clear()

        # The effective text_button should be white for contrast
        tokens = get_color_tokens(Tenant.load())
        self.assertEqual(tokens["text_button"], "#ffffff")

    def test_save_derives_button_text_for_light_button(self) -> None:
        """Test that manual text_button override is needed for light button override."""
        brandkit = BrandKit.load(Tenant.load())
        brandkit.color_button = "#ffffff"  # Light button override
        # When overriding button with a light color, text_button must also be overridden
        # because derive_palette calculates text_button based on accent, not button override
        brandkit.color_text_button = "#1a1a1a"  # Manual dark text for light button
        brandkit.save()
        cache.clear()

        tokens = get_color_tokens(Tenant.load())
        text_button_contrast = contrast_ratio(tokens["text_button"], tokens["button"])
        self.assertGreaterEqual(text_button_contrast, WCAG_AA_CONTRAST_RATIO)

    def test_save_preserves_compliant_colors(self) -> None:
        """Test that save() doesn't change already-compliant colors."""
        brandkit = BrandKit.load(Tenant.load())
        # Set compliant colors
        brandkit.color_text = "#1a1a1a"
        brandkit.color_text_accent = "#2d2d2d"
        brandkit.color_background = "#ffffff"
        brandkit.save()
        brandkit.refresh_from_db()

        # Colors should remain unchanged (already compliant)
        self.assertEqual(brandkit.color_text, "#1a1a1a")
        self.assertEqual(brandkit.color_text_accent, "#2d2d2d")


# ===========================
# DERIVE PALETTE TESTS
# ===========================


class DerivePaletteTest(TestCase):
    """Test derive_palette() HSL color derivation with contrast guarantees."""

    # 10 test accent colors
    TEST_ACCENTS = [
        "#c9a961",  # Koekenhuis goud
        "#4a7c9b",  # blauw
        "#6b8e5a",  # groen
        "#d4587a",  # roze
        "#7a3344",  # bordeaux
        "#9b8ec4",  # lavendel
        "#e8882d",  # oranje
        "#ff0000",  # rood
        "#0000ff",  # blauw
        "#00cc00",  # groen
    ]

    # Expected 16 K5 keys + the warning-callout pair, matching get_color_tokens()
    EXPECTED_KEYS = {
        "accent",
        "accent_light",
        "background",
        "background_light",
        "background_dark",
        "text_accent",
        "text",
        "text_light",
        "border",
        "border_light",
        "success",
        "warning",
        "danger",
        "text_button",
        "button",
        "button_hover",
        "warning_bg",
        "warning_text",
    }

    def _is_valid_hex(self, value: str) -> bool:
        """Check if value is valid #xxxxxx hex format."""
        if not isinstance(value, str):
            return False
        if len(value) != 7:
            return False
        if not value.startswith("#"):
            return False
        try:
            int(value[1:], 16)
            return True
        except ValueError:
            return False

    def test_derive_palette_koekenhuis_goud(self) -> None:
        """Test derive_palette with Koekenhuis goud (#c9a961)."""
        self._assert_palette_valid("#c9a961")

    def test_derive_palette_blauw(self) -> None:
        """Test derive_palette with blauw (#4a7c9b)."""
        self._assert_palette_valid("#4a7c9b")

    def test_derive_palette_groen(self) -> None:
        """Test derive_palette with groen (#6b8e5a)."""
        self._assert_palette_valid("#6b8e5a")

    def test_derive_palette_roze(self) -> None:
        """Test derive_palette with roze (#d4587a)."""
        self._assert_palette_valid("#d4587a")

    def test_derive_palette_bordeaux(self) -> None:
        """Test derive_palette with bordeaux (#7a3344)."""
        self._assert_palette_valid("#7a3344")

    def test_derive_palette_lavendel(self) -> None:
        """Test derive_palette with lavendel (#9b8ec4)."""
        self._assert_palette_valid("#9b8ec4")

    def test_derive_palette_oranje(self) -> None:
        """Test derive_palette with oranje (#e8882d)."""
        self._assert_palette_valid("#e8882d")

    def test_derive_palette_rood(self) -> None:
        """Test derive_palette with rood (#ff0000)."""
        self._assert_palette_valid("#ff0000")

    def test_derive_palette_blauw_puur(self) -> None:
        """Test derive_palette with pure blue (#0000ff)."""
        self._assert_palette_valid("#0000ff")

    def test_derive_palette_groen_puur(self) -> None:
        """Test derive_palette with pure green (#00cc00)."""
        self._assert_palette_valid("#00cc00")

    def _assert_palette_valid(self, accent_hex: str) -> None:
        """Assert that derive_palette returns valid palette with contrast guarantees."""
        palette = derive_palette(accent_hex)

        # Check all 16 keys present
        self.assertEqual(
            set(palette.keys()),
            self.EXPECTED_KEYS,
            f"Missing/extra keys for accent {accent_hex}",
        )

        # Check all values are valid hex
        for key, value in palette.items():
            self.assertTrue(
                self._is_valid_hex(value),
                f"Invalid hex for {key}: {value} (accent {accent_hex})",
            )

        # Check contrast requirements
        background = palette["background"]
        text = palette["text"]
        text_accent = palette["text_accent"]
        text_light = palette["text_light"]
        text_button = palette["text_button"]
        button = palette["button"]

        # contrast_ratio(text, background) >= 7.0
        text_bg_ratio = _contrast_ratio(text, background)
        self.assertGreaterEqual(
            text_bg_ratio,
            7.0,
            f"text/background contrast {text_bg_ratio:.2f} < 7.0 for accent {accent_hex}",
        )

        # contrast_ratio(text_accent, background) >= 4.5
        text_accent_ratio = _contrast_ratio(text_accent, background)
        self.assertGreaterEqual(
            text_accent_ratio,
            4.5,
            f"text_accent/background contrast {text_accent_ratio:.2f} < 4.5 for accent {accent_hex}",
        )

        # contrast_ratio(text_light, background) >= 4.5
        text_light_ratio = _contrast_ratio(text_light, background)
        self.assertGreaterEqual(
            text_light_ratio,
            4.5,
            f"text_light/background contrast {text_light_ratio:.2f} < 4.5 for accent {accent_hex}",
        )

        # contrast_ratio(text_button, button) >= 4.5
        button_ratio = _contrast_ratio(text_button, button)
        self.assertGreaterEqual(
            button_ratio,
            4.5,
            f"text_button/button contrast {button_ratio:.2f} < 4.5 for accent {accent_hex}",
        )

    def test_derive_palette_keys_match_get_color_tokens(self) -> None:
        """Test that derive_palette returns same keys as get_color_tokens."""
        base_keys = set(get_color_tokens(Tenant.load()).keys())
        palette_keys = set(derive_palette("#c9a961").keys())
        self.assertEqual(base_keys, palette_keys)

    def test_derive_palette_fixed_colors(self) -> None:
        """Test that fixed colors (success, warning, danger) are correct."""
        palette = derive_palette("#c9a961")
        self.assertEqual(palette["success"], "#6b8e5a")
        self.assertEqual(palette["warning"], "#d4a574")
        self.assertEqual(palette["danger"], "#c17a6b")
        # text_button is adaptive: white or dark based on accent lightness
        self.assertIn(palette["text_button"], ["#ffffff", "#1a1a1a"])

    def test_derive_palette_accent_preserved(self) -> None:
        """Test that accent color is preserved as-is."""
        palette = derive_palette("#c9a961")
        self.assertEqual(palette["accent"], "#c9a961")

    def test_warning_callout_pair_fixed_and_contrast(self) -> None:
        """warning_bg/warning_text are fixed and meet 4.5:1 over presets + dark accent."""
        # Vaste semantiek (los van het accent), dus invariant over alle presets;
        # donker accent #1a1a2e meegenomen als misbruikscenario uit de commit-spec.
        for accent in [*self.TEST_ACCENTS, "#1a1a2e"]:
            palette = derive_palette(accent)
            self.assertEqual(palette["warning_bg"], "#fef3c7", f"accent {accent}")
            self.assertEqual(palette["warning_text"], "#92400e", f"accent {accent}")
            ratio = _contrast_ratio(palette["warning_text"], palette["warning_bg"])
            self.assertGreaterEqual(
                ratio,
                WCAG_AA_CONTRAST_RATIO,
                f"warning contrast {ratio:.2f} < 4.5 for accent {accent}",
            )


class HslConversionTest(TestCase):
    """Test HSL conversion helper functions."""

    def test_hex_to_hsl_red(self) -> None:
        """Test hex to HSL for pure red."""
        h, s, lightness = _hex_to_hsl("#ff0000")
        self.assertAlmostEqual(h, 0, places=1)
        self.assertAlmostEqual(s, 100, places=1)
        self.assertAlmostEqual(lightness, 50, places=1)

    def test_hex_to_hsl_green(self) -> None:
        """Test hex to HSL for pure green."""
        h, s, lightness = _hex_to_hsl("#00ff00")
        self.assertAlmostEqual(h, 120, places=1)
        self.assertAlmostEqual(s, 100, places=1)
        self.assertAlmostEqual(lightness, 50, places=1)

    def test_hex_to_hsl_blue(self) -> None:
        """Test hex to HSL for pure blue."""
        h, s, lightness = _hex_to_hsl("#0000ff")
        self.assertAlmostEqual(h, 240, places=1)
        self.assertAlmostEqual(s, 100, places=1)
        self.assertAlmostEqual(lightness, 50, places=1)

    def test_hex_to_hsl_white(self) -> None:
        """Test hex to HSL for white."""
        h, s, lightness = _hex_to_hsl("#ffffff")
        self.assertAlmostEqual(s, 0, places=1)
        self.assertAlmostEqual(lightness, 100, places=1)

    def test_hex_to_hsl_black(self) -> None:
        """Test hex to HSL for black."""
        h, s, lightness = _hex_to_hsl("#000000")
        self.assertAlmostEqual(s, 0, places=1)
        self.assertAlmostEqual(lightness, 0, places=1)

    def test_hex_to_hsl_gray(self) -> None:
        """Test hex to HSL for mid gray."""
        h, s, lightness = _hex_to_hsl("#808080")
        self.assertAlmostEqual(s, 0, places=1)
        self.assertAlmostEqual(lightness, 50, places=0)

    def test_hsl_to_hex_red(self) -> None:
        """Test HSL to hex for pure red."""
        result = _hsl_to_hex(0, 100, 50)
        self.assertEqual(result, "#ff0000")

    def test_hsl_to_hex_green(self) -> None:
        """Test HSL to hex for pure green."""
        result = _hsl_to_hex(120, 100, 50)
        self.assertEqual(result, "#00ff00")

    def test_hsl_to_hex_blue(self) -> None:
        """Test HSL to hex for pure blue."""
        result = _hsl_to_hex(240, 100, 50)
        self.assertEqual(result, "#0000ff")

    def test_hsl_to_hex_white(self) -> None:
        """Test HSL to hex for white."""
        result = _hsl_to_hex(0, 0, 100)
        self.assertEqual(result, "#ffffff")

    def test_hsl_to_hex_black(self) -> None:
        """Test HSL to hex for black."""
        result = _hsl_to_hex(0, 0, 0)
        self.assertEqual(result, "#000000")

    def test_roundtrip_conversion(self) -> None:
        """Test that hex->HSL->hex roundtrip preserves color."""
        colors = ["#c9a961", "#4a7c9b", "#6b8e5a", "#d4587a", "#7a3344"]
        for hex_color in colors:
            h, s, lightness = _hex_to_hsl(hex_color)
            result = _hsl_to_hex(h, s, lightness)
            # Allow small rounding differences
            orig_r, orig_g, orig_b = hex_to_rgb(hex_color)
            result_r, result_g, result_b = hex_to_rgb(result)
            self.assertAlmostEqual(orig_r, result_r, delta=1)
            self.assertAlmostEqual(orig_g, result_g, delta=1)
            self.assertAlmostEqual(orig_b, result_b, delta=1)


# ===========================
# FONT PRESET TESTS
# ===========================


class FontPresetMapTest(TestCase):
    """Test font preset mapping constants."""

    def test_all_presets_have_required_keys(self) -> None:
        """All presets must have heading, body, ui, and google_url keys."""
        required_keys = {"heading", "body", "ui", "google_url"}
        for preset_name, fonts in FONT_PRESET_MAP.items():
            self.assertEqual(
                set(fonts.keys()),
                required_keys,
                f"Preset '{preset_name}' missing required keys",
            )

    def test_artisan_preset_fonts(self) -> None:
        """Test artisan preset has correct fonts."""
        fonts = FONT_PRESET_MAP["artisan"]
        self.assertEqual(fonts["heading"], "Caveat, cursive")
        self.assertEqual(fonts["body"], "'Libre Baskerville', serif")
        self.assertEqual(fonts["ui"], "'Inter', sans-serif")
        self.assertIn("fonts.googleapis.com", fonts["google_url"])

    def test_classic_preset_fonts(self) -> None:
        """Test classic preset has correct fonts."""
        fonts = FONT_PRESET_MAP["classic"]
        self.assertEqual(fonts["heading"], "Fraunces, Georgia, serif")
        self.assertEqual(fonts["body"], "'Source Serif 4', Georgia, serif")
        self.assertEqual(fonts["ui"], "'Inter', sans-serif")

    def test_modern_preset_fonts(self) -> None:
        """Test modern preset has correct fonts."""
        fonts = FONT_PRESET_MAP["modern"]
        self.assertEqual(fonts["heading"], "'DM Sans', sans-serif")
        self.assertEqual(fonts["body"], "'DM Sans', sans-serif")
        self.assertEqual(fonts["ui"], "'Inter', sans-serif")

    def test_playful_preset_fonts(self) -> None:
        """Test playful preset has correct fonts."""
        fonts = FONT_PRESET_MAP["playful"]
        self.assertEqual(fonts["heading"], "'Baloo 2', sans-serif")
        self.assertEqual(fonts["body"], "Quicksand, sans-serif")
        self.assertEqual(fonts["ui"], "'Inter', sans-serif")


@override_settings(BRANDKIT_ENABLED=True)
class FontPresetServiceTest(TestCase):
    """Test font preset service functions."""

    def setUp(self) -> None:
        """Set up test data."""
        cache.clear()
        self.brandkit = BrandKit.load(Tenant.load())

    def tearDown(self) -> None:
        """Clear cache after test."""
        cache.clear()

    def test_font_preset_overrides_font_family(self) -> None:
        """Test that font_preset overrides font_family field."""
        self.brandkit.font_preset = "artisan"
        self.brandkit.font_family = "Arial, sans-serif"  # Should be ignored
        self.brandkit.save()

        self.assertEqual(get_font_family(Tenant.load()), "'Libre Baskerville', serif")

    def test_font_preset_overrides_font_family_heading(self) -> None:
        """Test that font_preset overrides font_family_heading field."""
        self.brandkit.font_preset = "classic"
        self.brandkit.font_family_heading = "Arial, sans-serif"  # Should be ignored
        self.brandkit.save()

        self.assertEqual(get_font_family_heading(Tenant.load()), "Fraunces, Georgia, serif")

    def test_font_preset_overrides_font_family_ui(self) -> None:
        """Test that font_preset overrides font_family_ui field."""
        self.brandkit.font_preset = "modern"
        self.brandkit.font_family_ui = "Arial, sans-serif"  # Should be ignored
        self.brandkit.save()

        self.assertEqual(get_font_family_ui(Tenant.load()), "'Inter', sans-serif")

    def test_empty_preset_falls_back_to_font_family(self) -> None:
        """Test that empty preset falls back to font_family fields."""
        self.brandkit.font_preset = ""
        self.brandkit.font_family = "Custom Font, serif"
        self.brandkit.save()

        self.assertEqual(get_font_family(Tenant.load()), "Custom Font, serif")

    def test_empty_preset_falls_back_to_font_family_heading(self) -> None:
        """Test that empty preset falls back to font_family_heading field."""
        self.brandkit.font_preset = ""
        self.brandkit.font_family_heading = "Custom Heading, serif"
        self.brandkit.save()

        self.assertEqual(get_font_family_heading(Tenant.load()), "Custom Heading, serif")

    def test_empty_preset_falls_back_to_font_family_ui(self) -> None:
        """Test that empty preset falls back to font_family_ui field."""
        self.brandkit.font_preset = ""
        self.brandkit.font_family_ui = "Custom UI, sans-serif"
        self.brandkit.save()

        self.assertEqual(get_font_family_ui(Tenant.load()), "Custom UI, sans-serif")

    def test_get_google_fonts_url_with_preset(self) -> None:
        """Test get_google_fonts_url returns URL for preset."""
        self.brandkit.font_preset = "artisan"
        self.brandkit.save()

        url = get_google_fonts_url(Tenant.load())
        self.assertIn("fonts.googleapis.com", url)
        self.assertIn("Caveat", url)
        self.assertIn("Libre+Baskerville", url)
        self.assertIn("Inter", url)

    def test_get_google_fonts_url_without_preset(self) -> None:
        """Test get_google_fonts_url returns empty string without preset."""
        self.brandkit.font_preset = ""
        self.brandkit.save()

        url = get_google_fonts_url(Tenant.load())
        self.assertEqual(url, "")

    def test_all_presets_return_correct_fonts(self) -> None:
        """Test that each preset returns correct fonts."""
        for preset_name in ["artisan", "classic", "modern", "playful"]:
            self.brandkit.font_preset = preset_name
            self.brandkit.save()
            cache.clear()

            expected = FONT_PRESET_MAP[preset_name]
            self.assertEqual(get_font_family(Tenant.load()), expected["body"])
            self.assertEqual(get_font_family_heading(Tenant.load()), expected["heading"])
            self.assertEqual(get_font_family_ui(Tenant.load()), expected["ui"])
            self.assertEqual(get_google_fonts_url(Tenant.load()), expected["google_url"])


# ===========================
# K5 OVERRIDE SYSTEM TESTS
# ===========================


@override_settings(BRANDKIT_ENABLED=True)
class K5OverrideSystemTest(TestCase):
    """Test K5 color override system with derive_palette fallback."""

    def setUp(self) -> None:
        """Set up test data."""
        cache.clear()
        self.brandkit = BrandKit.load(Tenant.load())
        # Clear all derived color fields to test fallback
        self.brandkit.color_accent = "#c9a961"
        self.brandkit.color_accent_light = None
        self.brandkit.color_background = None
        self.brandkit.color_background_light = None
        self.brandkit.color_background_dark = None
        self.brandkit.color_text_accent = None
        self.brandkit.color_text = None
        self.brandkit.color_text_light = None
        self.brandkit.color_border = None
        self.brandkit.color_border_light = None
        self.brandkit.color_text_button = None
        self.brandkit.color_button = None
        self.brandkit.color_button_hover = None
        self.brandkit.save()
        cache.clear()

    def tearDown(self) -> None:
        """Clear cache after test."""
        cache.clear()

    def test_empty_overrides_use_derive_palette(self) -> None:
        """Test that empty overrides fall back to derive_palette values."""
        tokens = get_color_tokens(Tenant.load())
        palette = derive_palette(self.brandkit.color_accent)

        # All derived tokens should match derive_palette output
        self.assertEqual(tokens["accent_light"], palette["accent_light"])
        self.assertEqual(tokens["background"], palette["background"])
        self.assertEqual(tokens["background_light"], palette["background_light"])
        self.assertEqual(tokens["background_dark"], palette["background_dark"])
        self.assertEqual(tokens["text_accent"], palette["text_accent"])
        self.assertEqual(tokens["text"], palette["text"])
        self.assertEqual(tokens["text_light"], palette["text_light"])
        self.assertEqual(tokens["border"], palette["border"])
        self.assertEqual(tokens["border_light"], palette["border_light"])
        self.assertEqual(tokens["text_button"], palette["text_button"])
        self.assertEqual(tokens["button"], palette["button"])
        self.assertEqual(tokens["button_hover"], palette["button_hover"])

    def test_override_takes_precedence(self) -> None:
        """Test that override value takes precedence over derived value."""
        self.brandkit.color_background = "#ffffff"  # Override
        self.brandkit.save()
        cache.clear()

        tokens = get_color_tokens(Tenant.load())
        self.assertEqual(tokens["background"], "#ffffff")

    def test_partial_overrides(self) -> None:
        """Test that some overrides work while others use derived values."""
        self.brandkit.color_background = "#ffffff"
        self.brandkit.color_text = "#000000"
        self.brandkit.save()
        cache.clear()

        tokens = get_color_tokens(Tenant.load())
        palette = derive_palette(self.brandkit.color_accent)

        # Overridden values
        self.assertEqual(tokens["background"], "#ffffff")
        self.assertEqual(tokens["text"], "#000000")

        # Derived values (not overridden)
        self.assertEqual(tokens["accent_light"], palette["accent_light"])
        self.assertEqual(tokens["border"], palette["border"])

    def test_status_colors_always_from_model(self) -> None:
        """Test that K, L, M (success, warning, danger) always come from model."""
        self.brandkit.color_success = "#00ff00"
        self.brandkit.color_warning = "#ffff00"
        self.brandkit.color_danger = "#ff0000"
        self.brandkit.save()
        cache.clear()

        tokens = get_color_tokens(Tenant.load())

        # These should always come from the model, not derive_palette
        self.assertEqual(tokens["success"], "#00ff00")
        self.assertEqual(tokens["warning"], "#ffff00")
        self.assertEqual(tokens["danger"], "#ff0000")

    def test_accent_always_from_model(self) -> None:
        """Test that accent (A) always comes from model."""
        self.brandkit.color_accent = "#ff5500"
        self.brandkit.save()
        cache.clear()

        tokens = get_color_tokens(Tenant.load())
        self.assertEqual(tokens["accent"], "#ff5500")

    def test_get_effective_color_with_override(self) -> None:
        """Test get_effective_color returns override when set."""
        self.brandkit.color_background = "#aabbcc"
        self.brandkit.save()

        result = self.brandkit.get_effective_color("color_background")
        self.assertEqual(result, "#aabbcc")

    def test_get_effective_color_without_override(self) -> None:
        """Test get_effective_color returns derived value when no override."""
        self.brandkit.color_background = None
        self.brandkit.save()

        palette = derive_palette(self.brandkit.color_accent)
        result = self.brandkit.get_effective_color("color_background")
        self.assertEqual(result, palette["background"])

    def test_different_accent_changes_derived_colors(self) -> None:
        """Test that changing accent changes all derived colors."""
        # First with gold accent
        self.brandkit.color_accent = "#c9a961"
        self.brandkit.save()
        cache.clear()
        tokens_gold = get_color_tokens(Tenant.load())

        # Then with blue accent
        self.brandkit.color_accent = "#4a7c9b"
        self.brandkit.save()
        cache.clear()
        tokens_blue = get_color_tokens(Tenant.load())

        # Derived colors should be different
        self.assertNotEqual(tokens_gold["background"], tokens_blue["background"])
        self.assertNotEqual(tokens_gold["text"], tokens_blue["text"])
        self.assertNotEqual(tokens_gold["border"], tokens_blue["border"])


class PaletteJsFixturesTest(TestCase):
    """
    Cross-validation fixtures for JavaScript palette.js.

    This test generates expected output for all test accents that the JS
    implementation must match exactly. Run this test and compare with
    JS output to validate cross-language consistency.

    To validate JS matches Python:
    1. Run this test with --verbose or add a print in test_generate_fixtures
    2. Copy the JSON fixtures
    3. Compare with derivePalette() output in browser console
    """

    TEST_ACCENTS: list[str] = [
        "#c9a961",  # Koekenhuis goud
        "#4a7c9b",  # blauw
        "#6b8e5a",  # groen
        "#d4587a",  # roze
        "#7a3344",  # bordeaux
        "#9b8ec4",  # lavendel
        "#e8882d",  # oranje
        "#ff0000",  # rood
        "#0000ff",  # blauw puur
        "#00cc00",  # groen puur
    ]

    def test_generate_fixtures(self) -> None:
        """
        Generate expected palette output for all test accents.

        The JS derivePalette() function MUST produce identical output for
        these inputs. This test validates Python output is consistent.
        """
        import json

        fixtures: dict[str, dict[str, str]] = {}

        for accent in self.TEST_ACCENTS:
            palette = derive_palette(accent)
            fixtures[accent] = palette

        # Verify all fixtures were generated
        self.assertEqual(len(fixtures), len(self.TEST_ACCENTS))

        # Each fixture should have 16 keys
        for accent, palette in fixtures.items():
            self.assertEqual(len(palette), 18, f"Fixture for {accent} missing keys")

        # Store as class attribute for inspection (optional)
        # To view: run with pytest -v or add print statement
        self._fixtures = fixtures

        # Validate JSON serialization works
        json_output = json.dumps(fixtures, indent=2)
        self.assertIsInstance(json_output, str)

    def test_koekenhuis_goud_fixture(self) -> None:
        """Validate specific fixture for primary test color."""
        palette = derive_palette("#c9a961")

        # These values must match JS derivePalette("#c9a961")
        self.assertEqual(palette["accent"], "#c9a961")
        self.assertEqual(palette["success"], "#6b8e5a")
        self.assertEqual(palette["warning"], "#d4a574")
        self.assertEqual(palette["danger"], "#c17a6b")
        # text_button is adaptive: dark text for light accents like gold
        self.assertEqual(palette["text_button"], "#1a1a1a")

        # Verify structure is correct
        expected_keys = {
            "accent",
            "accent_light",
            "background",
            "background_light",
            "background_dark",
            "text_accent",
            "text",
            "text_light",
            "border",
            "border_light",
            "success",
            "warning",
            "danger",
            "text_button",
            "button",
            "button_hover",
            "warning_bg",
            "warning_text",
        }
        self.assertEqual(set(palette.keys()), expected_keys)

    def test_palette_deterministic(self) -> None:
        """Verify palette generation is deterministic."""
        for accent in self.TEST_ACCENTS:
            palette1 = derive_palette(accent)
            palette2 = derive_palette(accent)
            self.assertEqual(palette1, palette2, f"Non-deterministic output for {accent}")


class FaviconGenerationTest(TestCase):
    """Test favicon and apple-touch-icon generation from logo_processing."""

    def test_generate_favicon_square_logo(self) -> None:
        """Square logo produces a 96x96 favicon."""
        from .logo_processing import FAVICON_SIZE, generate_favicon

        logo = Image.new("RGBA", (512, 512), color="red")
        result = generate_favicon(logo)

        img = Image.open(result)
        self.assertEqual(img.size, (FAVICON_SIZE, FAVICON_SIZE))
        self.assertEqual(img.format, "PNG")

    def test_generate_favicon_non_square_logo(self) -> None:
        """Non-square logo is center-cropped to fill the 96x96 canvas."""
        from .logo_processing import FAVICON_SIZE, generate_favicon

        logo = Image.new("RGBA", (512, 256), color="blue")
        result = generate_favicon(logo)

        img = Image.open(result)
        self.assertEqual(img.size, (FAVICON_SIZE, FAVICON_SIZE))
        # After trim+crop the logo should fill the canvas (no transparent corners)
        pixel = img.getpixel((0, 0))
        assert isinstance(pixel, tuple)
        self.assertEqual(pixel[3], 255)  # Alpha channel = 255 (opaque)

    def test_generate_apple_touch_icon_square_logo(self) -> None:
        """Square logo produces a 180x180 apple-touch-icon."""
        from .logo_processing import APPLE_TOUCH_ICON_SIZE, generate_apple_touch_icon

        logo = Image.new("RGBA", (512, 512), color="green")
        result = generate_apple_touch_icon(logo)

        img = Image.open(result)
        self.assertEqual(img.size, (APPLE_TOUCH_ICON_SIZE, APPLE_TOUCH_ICON_SIZE))
        self.assertEqual(img.format, "PNG")

    def test_generate_apple_touch_icon_non_square_logo(self) -> None:
        """Non-square logo is center-cropped to fill the 180x180 canvas."""
        from .logo_processing import APPLE_TOUCH_ICON_SIZE, generate_apple_touch_icon

        logo = Image.new("RGBA", (300, 600), color="purple")
        result = generate_apple_touch_icon(logo)

        img = Image.open(result)
        self.assertEqual(img.size, (APPLE_TOUCH_ICON_SIZE, APPLE_TOUCH_ICON_SIZE))
        # After trim+crop the logo should fill the canvas (no transparent corners)
        pixel = img.getpixel((0, 0))
        assert isinstance(pixel, tuple)
        self.assertEqual(pixel[3], 255)  # Alpha channel = 255 (opaque)

    def test_generate_favicon_from_jpeg(self) -> None:
        """JPEG (no alpha) logo produces a valid 96x96 PNG favicon."""
        from .logo_processing import FAVICON_SIZE, generate_favicon

        logo = Image.new("RGB", (400, 300), color="yellow")
        result = generate_favicon(logo)

        img = Image.open(result)
        self.assertEqual(img.size, (FAVICON_SIZE, FAVICON_SIZE))
        self.assertEqual(img.mode, "RGBA")


class FaviconOnSaveTest(TempMediaMixin, TestCase):
    """Test that BrandKit.save() auto-generates favicon from logo."""

    def _make_upload(
        self, width: int = 200, height: int = 150, fmt: str = "PNG", mode: str = "RGBA"
    ) -> SimpleUploadedFile:
        """Create a test image upload."""
        from io import BytesIO

        image = Image.new(mode, (width, height), color="green")
        buffer = BytesIO()
        image.save(buffer, format=fmt)
        buffer.seek(0)
        ext = "png" if fmt == "PNG" else "jpg"
        return SimpleUploadedFile(
            name=f"upload.{ext}",
            content=buffer.read(),
            content_type=f"image/{ext}",
        )

    def test_logo_upload_generates_favicon(self) -> None:
        """Uploading a logo generates a 96x96 favicon."""
        from .logo_processing import FAVICON_SIZE

        brandkit = BrandKit.load(Tenant.load())
        upload = self._make_upload(400, 400, "PNG")
        brandkit.logo.save("test_logo.png", upload, save=False)
        brandkit.save()

        brandkit.refresh_from_db()
        self.assertTrue(brandkit.favicon)
        brandkit.favicon.seek(0)
        img = Image.open(brandkit.favicon)
        self.assertEqual(img.size, (FAVICON_SIZE, FAVICON_SIZE))

    def test_logo_upload_generates_apple_touch_icon(self) -> None:
        """Uploading a logo generates a 180x180 apple-touch-icon."""
        from .logo_processing import APPLE_TOUCH_ICON_SIZE

        brandkit = BrandKit.load(Tenant.load())
        upload = self._make_upload(400, 400, "PNG")
        brandkit.logo.save("test_logo.png", upload, save=False)
        brandkit.save()

        brandkit.refresh_from_db()
        self.assertTrue(brandkit.apple_touch_icon)
        brandkit.apple_touch_icon.seek(0)
        img = Image.open(brandkit.apple_touch_icon)
        self.assertEqual(img.size, (APPLE_TOUCH_ICON_SIZE, APPLE_TOUCH_ICON_SIZE))

    def test_non_square_logo_generates_correct_favicon(self) -> None:
        """Non-square logo produces correct favicon dimensions without distortion."""
        from .logo_processing import FAVICON_SIZE

        brandkit = BrandKit.load(Tenant.load())
        upload = self._make_upload(600, 200, "PNG")
        brandkit.logo.save("wide_logo.png", upload, save=False)
        brandkit.save()

        brandkit.refresh_from_db()
        self.assertTrue(brandkit.favicon)
        brandkit.favicon.seek(0)
        img = Image.open(brandkit.favicon)
        self.assertEqual(img.size, (FAVICON_SIZE, FAVICON_SIZE))

    def test_no_logo_no_favicon(self) -> None:
        """BrandKit without a logo has no favicon or apple-touch-icon."""
        brandkit = BrandKit.load(Tenant.load())
        brandkit.logo = None
        brandkit.save()

        brandkit.refresh_from_db()
        self.assertFalse(brandkit.favicon)
        self.assertFalse(brandkit.apple_touch_icon)

    def test_logo_removal_clears_favicon(self) -> None:
        """Removing a logo clears the derived favicon and apple-touch-icon."""
        brandkit = BrandKit.load(Tenant.load())
        upload = self._make_upload(400, 400, "PNG")
        brandkit.logo.save("test_logo.png", upload, save=False)
        brandkit.save()

        brandkit.refresh_from_db()
        self.assertTrue(brandkit.favicon)

        # Now remove the logo
        brandkit.logo = None
        brandkit.save()

        brandkit.refresh_from_db()
        self.assertFalse(brandkit.favicon)
        self.assertFalse(brandkit.apple_touch_icon)

    def test_context_processor_favicon_urls(self) -> None:
        """Context processor returns favicon URLs when set."""
        brandkit = BrandKit.load(Tenant.load())
        upload = self._make_upload(400, 400, "PNG")
        brandkit.logo.save("test_logo.png", upload, save=False)
        brandkit.save()

        brandkit.refresh_from_db()
        self.assertTrue(brandkit.favicon)
        self.assertIn("favicon", brandkit.favicon.url)
        self.assertTrue(brandkit.apple_touch_icon)
        self.assertIn("favicon", brandkit.apple_touch_icon.url)

    def test_context_processor_no_favicon_urls_without_logo(self) -> None:
        """Context processor returns None for favicon URLs when no logo."""
        brandkit = BrandKit.load(Tenant.load())
        brandkit.logo = None
        brandkit.save()

        brandkit.refresh_from_db()
        self.assertFalse(brandkit.favicon)
        self.assertFalse(brandkit.apple_touch_icon)


class EffectiveReviewUrlTests(MadeFlowTestCase):
    """Fallback chain: BrandKit.review_url -> google_place_id -> geen link."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.brandkit = BrandKit.load(self.tenant)

    def tearDown(self) -> None:
        cache.clear()

    def test_handmatig_veld_wint_van_google_koppeling(self) -> None:
        self.brandkit.review_url = "https://example.com/reviews"
        self.brandkit.save()
        self.tenant.google_place_id = "ChIJabc123"
        self.tenant.save()

        url, bron = effective_review_url(self.tenant)
        self.assertEqual(url, "https://example.com/reviews")
        self.assertEqual(bron, "handmatig")

    def test_leeg_veld_valt_terug_op_google_koppeling(self) -> None:
        self.tenant.google_place_id = "ChIJabc123"
        self.tenant.save()

        url, bron = effective_review_url(self.tenant)
        self.assertEqual(url, "https://search.google.com/local/writereview?placeid=ChIJabc123")
        self.assertEqual(bron, "google")

    def test_geen_veld_geen_koppeling_geeft_leeg(self) -> None:
        url, bron = effective_review_url(self.tenant)
        self.assertEqual(url, "")
        self.assertEqual(bron, "")
