"""
Integration tests for branding features.

Tests the full chain from BrandKit model through services to views.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings

from core.models import Tenant, TenantStaff
from core.test_utils import TempMediaMixin, delete_all_tenants

from .models import BrandKit
from .services import (
    FONT_PRESET_MAP,
    derive_palette,
    get_color_tokens,
    get_font_family_heading,
    get_google_fonts_url,
)

User = get_user_model()


@override_settings(BRANDKIT_ENABLED=True)
class ColorTokensIntegrationTest(TestCase):
    """Test the complete color tokens chain: BrandKit -> derive_palette -> get_color_tokens."""

    def setUp(self) -> None:
        """Set up test BrandKit instance."""
        cache.clear()
        self.tenant = Tenant.load()
        BrandKit.objects.all().delete()
        self.brandkit = BrandKit.objects.create(
            tenant=self.tenant,
            color_accent="#c9a961",
            app_title="Test Bakkerij",
        )

    def tearDown(self) -> None:
        """Clean up after each test."""
        cache.clear()

    def test_get_color_tokens_uses_derived_values_when_overrides_empty(self) -> None:
        """Test that get_color_tokens returns derived values when all overrides are None."""
        # Ensure all override fields are None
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

        # Get derived palette for comparison
        expected_palette = derive_palette("#c9a961")

        # Get tokens from service
        tokens = get_color_tokens(Tenant.load())

        # Verify derived values are used
        self.assertEqual(tokens["accent"], "#c9a961")
        self.assertEqual(tokens["accent_light"], expected_palette["accent_light"])
        self.assertEqual(tokens["background"], expected_palette["background"])
        self.assertEqual(tokens["background_light"], expected_palette["background_light"])
        self.assertEqual(tokens["background_dark"], expected_palette["background_dark"])
        self.assertEqual(tokens["text_accent"], expected_palette["text_accent"])
        self.assertEqual(tokens["text"], expected_palette["text"])
        self.assertEqual(tokens["text_light"], expected_palette["text_light"])
        self.assertEqual(tokens["border"], expected_palette["border"])
        self.assertEqual(tokens["border_light"], expected_palette["border_light"])
        self.assertEqual(tokens["text_button"], expected_palette["text_button"])
        self.assertEqual(tokens["button"], expected_palette["button"])
        self.assertEqual(tokens["button_hover"], expected_palette["button_hover"])

    def test_single_override_replaces_derived_value(self) -> None:
        """Test that setting one override field replaces only that derived value."""
        # Set one override - use a dark color that already meets contrast requirements
        # Model may adjust colors that don't meet WCAG AA contrast ratio
        override_color = "#2a4b6e"  # Dark blue that meets contrast
        self.brandkit.color_text_accent = override_color
        self.brandkit.save()
        cache.clear()

        # Get derived palette for comparison
        expected_palette = derive_palette("#c9a961")

        # Get tokens
        tokens = get_color_tokens(Tenant.load())

        # The overridden field should use the override value (may be adjusted for contrast)
        # The important thing is that it's NOT the derived value
        self.assertNotEqual(tokens["text_accent"], expected_palette["text_accent"])

        # Other fields should still use derived values
        self.assertEqual(tokens["accent_light"], expected_palette["accent_light"])
        self.assertEqual(tokens["background"], expected_palette["background"])
        self.assertEqual(tokens["text"], expected_palette["text"])
        self.assertEqual(tokens["button"], expected_palette["button"])

    def test_reset_override_reverts_to_derived_value(self) -> None:
        """Test that setting override to None reverts to derived value."""
        # Get derived palette for comparison first
        expected_palette = derive_palette("#c9a961")

        # Set override - use dark color that meets contrast requirements
        self.brandkit.color_text_accent = "#2a4b6e"
        self.brandkit.save()
        cache.clear()

        tokens_with_override = get_color_tokens(Tenant.load())
        # Override should NOT equal the derived value
        self.assertNotEqual(tokens_with_override["text_accent"], expected_palette["text_accent"])

        # Reset override
        self.brandkit.color_text_accent = None
        self.brandkit.save()
        cache.clear()

        # Should revert to derived value
        tokens_after_reset = get_color_tokens(Tenant.load())
        self.assertEqual(tokens_after_reset["text_accent"], expected_palette["text_accent"])

    def test_multiple_overrides_work_together(self) -> None:
        """Test that multiple overrides work correctly together."""
        # Set multiple overrides - use colors that meet contrast requirements
        self.brandkit.color_text_accent = "#2a4b6e"  # Dark blue
        self.brandkit.color_background = "#f8f8f8"  # Light gray (no contrast check)
        self.brandkit.color_button = "#1a3a5e"  # Dark blue for button
        self.brandkit.save()
        cache.clear()

        tokens = get_color_tokens(Tenant.load())

        # Verify overrides are set (may be adjusted for contrast)
        expected_palette = derive_palette("#c9a961")

        # These should NOT equal the derived values
        self.assertNotEqual(tokens["text_accent"], expected_palette["text_accent"])
        self.assertNotEqual(tokens["background"], expected_palette["background"])
        self.assertNotEqual(tokens["button"], expected_palette["button"])

        # Non-overridden fields use derived values
        self.assertEqual(tokens["text"], expected_palette["text"])
        self.assertEqual(tokens["border"], expected_palette["border"])

    def test_changing_accent_updates_derived_values(self) -> None:
        """Test that changing accent color updates all derived values."""
        # Initial tokens
        tokens1 = get_color_tokens(Tenant.load())

        # Change accent
        self.brandkit.color_accent = "#4a7c9b"  # Blue
        self.brandkit.save()
        cache.clear()

        # Get new tokens
        tokens2 = get_color_tokens(Tenant.load())
        expected_palette = derive_palette("#4a7c9b")

        # Verify accent changed
        self.assertEqual(tokens2["accent"], "#4a7c9b")

        # Verify derived values changed
        self.assertNotEqual(tokens1["background"], tokens2["background"])
        self.assertEqual(tokens2["background"], expected_palette["background"])


@override_settings(BRANDKIT_ENABLED=True)
class FontPresetIntegrationTest(TestCase):
    """Test the font preset chain: font_preset -> get_font_family_* -> get_google_fonts_url."""

    def setUp(self) -> None:
        """Set up test BrandKit instance."""
        cache.clear()
        self.tenant = Tenant.load()
        BrandKit.objects.all().delete()
        self.brandkit = BrandKit.objects.create(
            tenant=self.tenant,
            color_accent="#c9a961",
            app_title="Test Bakkerij",
        )

    def tearDown(self) -> None:
        """Clean up after each test."""
        cache.clear()

    def test_artisan_preset_sets_correct_fonts(self) -> None:
        """Test that artisan preset returns correct font families."""
        self.brandkit.font_preset = "artisan"
        self.brandkit.save()
        cache.clear()

        heading = get_font_family_heading(Tenant.load())
        google_url = get_google_fonts_url(Tenant.load())

        self.assertEqual(heading, "Caveat, cursive")
        self.assertIn("Caveat", google_url)
        self.assertIn("Libre+Baskerville", google_url)

    def test_classic_preset_sets_correct_fonts(self) -> None:
        """Test that classic preset returns correct font families."""
        self.brandkit.font_preset = "classic"
        self.brandkit.save()
        cache.clear()

        heading = get_font_family_heading(Tenant.load())
        google_url = get_google_fonts_url(Tenant.load())

        self.assertEqual(heading, "Fraunces, Georgia, serif")
        self.assertIn("Fraunces", google_url)
        self.assertIn("Source+Serif", google_url)

    def test_modern_preset_sets_correct_fonts(self) -> None:
        """Test that modern preset returns correct font families."""
        self.brandkit.font_preset = "modern"
        self.brandkit.save()
        cache.clear()

        heading = get_font_family_heading(Tenant.load())
        google_url = get_google_fonts_url(Tenant.load())

        self.assertEqual(heading, "'DM Sans', sans-serif")
        self.assertIn("DM+Sans", google_url)

    def test_playful_preset_sets_correct_fonts(self) -> None:
        """Test that playful preset returns correct font families."""
        self.brandkit.font_preset = "playful"
        self.brandkit.save()
        cache.clear()

        heading = get_font_family_heading(Tenant.load())
        google_url = get_google_fonts_url(Tenant.load())

        self.assertEqual(heading, "'Baloo 2', sans-serif")
        self.assertIn("Baloo+2", google_url)
        self.assertIn("Quicksand", google_url)

    def test_all_presets_in_font_preset_map(self) -> None:
        """Verify all presets have required keys in FONT_PRESET_MAP."""
        required_keys = {"heading", "body", "ui", "google_url"}

        for preset_name, preset_data in FONT_PRESET_MAP.items():
            with self.subTest(preset=preset_name):
                self.assertEqual(
                    set(preset_data.keys()),
                    required_keys,
                    f"Preset {preset_name} missing required keys",
                )


@override_settings(BRANDKIT_ENABLED=True)
class SettingsViewIntegrationTest(TestCase):
    """Test the settings view integration."""

    def setUp(self) -> None:
        """Set up test fixtures."""
        cache.clear()
        self.client = Client()
        self.user = User.objects.create_user(
            username="teststaff",
            email="staff@test.com",
            password="testpass123",
            is_staff=True,
        )
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            pk=1,
            name="Test Bakkerij",
            slug="test-bakkerij",
            domain="test.example.com",
            domain_verified=True,
            order_prefix="TST",
        )
        BrandKit.objects.all().delete()
        self.brandkit = BrandKit.objects.create(
            tenant=self.tenant,
            color_accent="#c9a961",
            app_title="Test Bakkerij",
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.bo_host = self.tenant.get_backoffice_domain()

    def tearDown(self) -> None:
        """Clean up after each test."""
        cache.clear()

    def test_settings_view_returns_200(self) -> None:
        """Test that GET request to settings returns 200."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.get("/settings/", HTTP_HOST=self.bo_host)

        self.assertEqual(response.status_code, 200)

    def test_settings_view_redirects_if_not_logged_in(self) -> None:
        """Test that settings view redirects anonymous users."""
        response = self.client.get("/settings/", HTTP_HOST=self.bo_host)

        self.assertEqual(response.status_code, 302)
        redirect_url = str(response.get("Location", ""))
        self.assertIn("login", redirect_url)

    def test_settings_view_requires_staff(self) -> None:
        """Test that settings view requires staff permission."""
        # Create non-staff user
        regular_user = User.objects.create_user(
            username="regular",
            email="regular@test.com",
            password="testpass123",
            is_staff=False,
        )
        self.client.login(username="regular", password="testpass123")

        response = self.client.get("/settings/", HTTP_HOST=self.bo_host)

        # Should redirect to login or show 403
        self.assertIn(response.status_code, [302, 403])

    def test_settings_tab_uitstraling_returns_200(self) -> None:
        """Test that uitstraling tab returns 200."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.get("/settings/uitstraling/", HTTP_HOST=self.bo_host)

        self.assertEqual(response.status_code, 200)

    def test_settings_tab_bestelproces_returns_200(self) -> None:
        """Test that bestelproces tab returns 200."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.get("/settings/bestelproces/", HTTP_HOST=self.bo_host)

        self.assertEqual(response.status_code, 200)

    def test_post_uitstraling_saves_color_accent(self) -> None:
        """Test that POST to uitstraling tab saves color_accent."""
        self.client.login(username="teststaff", password="testpass123")

        new_color = "#4a7c9b"
        response = self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": new_color,
                "font_preset": "artisan",
            },
            HTTP_HOST=self.bo_host,
        )

        # Should redirect after successful save
        self.assertIn(response.status_code, [200, 302])

        # Verify saved
        self.brandkit.refresh_from_db()
        self.assertEqual(self.brandkit.color_accent, new_color)

    def test_post_uitstraling_saves_shop_kleuren(self) -> None:
        """POST slaat de twee webshop-scoped kleuren op de BrandKit op."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": "#c9a961",
                "font_preset": "artisan",
                "shop_color_background": "#2b2622",
                "shop_color_tile": "#f7f3ee",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertEqual(self.brandkit.shop_color_background, "#2b2622")
        self.assertEqual(self.brandkit.shop_color_tile, "#f7f3ee")

    def test_post_uitstraling_leeg_veld_wist_naar_afgeleid(self) -> None:
        """Een ingevuld shop-veld leegmaken wist het terug naar afgeleid ("")."""
        self.brandkit.shop_color_background = "#2b2622"
        self.brandkit.shop_color_tile = "#f7f3ee"
        self.brandkit.save()
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": "#c9a961",
                "font_preset": "artisan",
                "shop_color_background": "",
                "shop_color_tile": "",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertEqual(self.brandkit.shop_color_background, "")
        self.assertEqual(self.brandkit.shop_color_tile, "")

    def test_post_uitstraling_ongeldige_shop_hex_geen_opslag(self) -> None:
        """Ongeldige hex -> full_clean weigert, niets opgeslagen (fail-closed)."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": "#c9a961",
                "font_preset": "artisan",
                "shop_color_background": "nothex!",
            },
            HTTP_HOST=self.bo_host,
        )

        # PRG: altijd 302; de garantie is dat de ongeldige waarde NIET landt.
        self.assertEqual(response.status_code, 302)
        self.brandkit.refresh_from_db()
        self.assertEqual(self.brandkit.shop_color_background, "")

    def test_settings_bestelproces_shows_payment_checkboxes(self) -> None:
        """Settings bestelproces tab shows payment method checkboxes."""
        from products.models import PriceCategory

        PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail", "is_default": True}
        )
        self.client.login(username="teststaff", password="testpass123")
        # Kaart staat sinds PLAN_BACKOFFICE_OPRUIMEN COMMIT_16b op de tab Betalingen.
        response = self.client.get("/settings/betalingen/", HTTP_HOST=self.bo_host)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Online betalen")
        self.assertContains(response, "Afrekenen bij afhalen")
        self.assertContains(response, "Betaalwijzes per klantgroep")

    def test_settings_bestelproces_saves_payment_methods(self) -> None:
        """POST saves payment methods per category."""
        from products.models import PriceCategory

        cat, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail", "is_default": True}
        )
        self.client.login(username="teststaff", password="testpass123")
        response = self.client.post(
            "/settings/betalingen/",
            {
                "betaalwijzes_form": "1",
                f"payment_mollie_{cat.pk}": "on",
                f"payment_cod_{cat.pk}": "on",
            },
            HTTP_HOST=self.bo_host,
        )
        self.assertIn(response.status_code, [200, 302])
        cat.refresh_from_db()
        self.assertEqual(cat.allowed_payment_methods, ["mollie", "cod"])

    def test_settings_bestelproces_no_on_account_for_default(self) -> None:
        """Default category should not show on_account checkbox."""
        from products.models import PriceCategory

        cat, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail", "is_default": True}
        )
        self.client.login(username="teststaff", password="testpass123")
        response = self.client.get("/settings/betalingen/", HTTP_HOST=self.bo_host)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertNotIn(f"payment_on_account_{cat.pk}", content)

    def test_post_bestelproces_saves_fulfilment_mode(self) -> None:
        """Test that POST to bestelproces tab saves fulfilment_mode."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "delivery_only",  # Use valid choice value
                "order_cutoff_days": "2",
            },
            HTTP_HOST=self.bo_host,
        )

        # Should redirect after successful save
        self.assertIn(response.status_code, [200, 302])

        # Verify saved - reload from database
        from core.models import Tenant

        tenant = Tenant.objects.get(pk=self.tenant.pk)
        self.assertEqual(tenant.fulfilment_mode, "delivery_only")

    def test_post_bestelproces_saves_minimum_order_amount(self) -> None:
        """Test that POST with minimum_order_amount saves correctly (comma → dot)."""
        from decimal import Decimal

        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "pickup_and_delivery",
                "order_cutoff_days": "1",
                "minimum_order_amount": "25,00",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])

        from core.models import Tenant

        tenant = Tenant.objects.get(pk=self.tenant.pk)
        self.assertEqual(tenant.minimum_order_amount, Decimal("25.00"))

    def test_post_bestelproces_clears_minimum_order_amount(self) -> None:
        """Test that POST with empty minimum_order_amount sets None."""
        from decimal import Decimal

        from core.models import Tenant

        self.tenant.minimum_order_amount = Decimal("25.00")
        self.tenant.save()

        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "pickup_and_delivery",
                "order_cutoff_days": "1",
                "minimum_order_amount": "",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])

        tenant = Tenant.objects.get(pk=self.tenant.pk)
        self.assertIsNone(tenant.minimum_order_amount)

    def test_get_bestelproces_shows_minimum_order_amount(self) -> None:
        """Test that GET bestelproces tab shows minimum_order_amount in form."""
        from decimal import Decimal

        self.tenant.minimum_order_amount = Decimal("15.00")
        self.tenant.save()

        self.client.login(username="teststaff", password="testpass123")

        response = self.client.get("/settings/bestelproces/", HTTP_HOST=self.bo_host)

        self.assertEqual(response.status_code, 200)
        # nl-nl locale renders Decimal with comma separator
        self.assertContains(response, "15,00")

    def test_invalid_tab_redirects_to_default(self) -> None:
        """Test that invalid tab redirects to default (uitstraling)."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.get("/settings/invalidtab/", HTTP_HOST=self.bo_host)

        self.assertEqual(response.status_code, 302)
        self.assertIn("/settings/uitstraling/", response["Location"])

    def test_post_socials_saves_whatsapp_number(self) -> None:
        """Test that POST to socials tab saves whatsapp_number."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/socials/",
            {
                "social_instagram": "",
                "social_facebook": "",
                "social_tiktok": "",
                "whatsapp_number": "31612345678",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertEqual(self.brandkit.whatsapp_number, "31612345678")

    def test_post_socials_clears_whatsapp_number(self) -> None:
        """Test that POST with empty whatsapp_number clears it."""
        self.brandkit.whatsapp_number = "31612345678"
        self.brandkit.save()
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/socials/",
            {
                "social_instagram": "",
                "social_facebook": "",
                "social_tiktok": "",
                "whatsapp_number": "",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertEqual(self.brandkit.whatsapp_number, "")

    def test_post_socials_saves_keurmerk(self) -> None:
        self.client.login(username="teststaff", password="testpass123")
        self.client.post(
            "/settings/socials/",
            {
                "keurmerk_orgaan": "Testcontrole",
                "keurmerk_nummer": "TC-123",
                "keurmerk_code": "XX-BIO-99",
                "keurmerk_link": "https://voorbeeld.test/c",
            },
            HTTP_HOST=self.bo_host,
        )
        self.brandkit.refresh_from_db()
        self.assertEqual(self.brandkit.keurmerk_regel, "Testcontrole TC-123 · XX-BIO-99")
        self.assertEqual(self.brandkit.keurmerk_link, "https://voorbeeld.test/c")

    def test_post_socials_http_keurmerk_link_bewaart_niets(self) -> None:
        self.client.login(username="teststaff", password="testpass123")
        self.client.post(
            "/settings/socials/",
            {"keurmerk_nummer": "TC-123", "keurmerk_link": "http://voorbeeld.test/c"},
            HTTP_HOST=self.bo_host,
        )
        self.brandkit.refresh_from_db()
        self.assertEqual((self.brandkit.keurmerk_nummer, self.brandkit.keurmerk_link), ("", ""))

    def test_get_socials_loads_whatsapp_number(self) -> None:
        """Test that GET socials tab shows whatsapp_number in form."""
        self.brandkit.whatsapp_number = "31698765432"
        self.brandkit.save()
        cache.clear()
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.get("/settings/socials/", HTTP_HOST=self.bo_host)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "31698765432")

    def test_post_socials_invalid_url_shows_error(self) -> None:
        """POST with invalid social URL shows error and does not save."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/socials/",
            {
                "social_instagram": "niet-een-url",
                "social_facebook": "",
                "social_tiktok": "",
                "whatsapp_number": "",
            },
            follow=True,
            HTTP_HOST=self.bo_host,
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        error_messages = [str(m) for m in messages_list if m.level_tag == "error"]
        self.assertTrue(len(error_messages) > 0)

        # Field should NOT be saved
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.social_instagram, "")

    def test_post_socials_valid_urls_saves(self) -> None:
        """POST with valid social URLs saves successfully."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/socials/",
            {
                "social_instagram": "https://instagram.com/bakkerij",
                "social_facebook": "https://facebook.com/bakkerij",
                "social_tiktok": "https://tiktok.com/@bakkerij",
                "whatsapp_number": "31612345678",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.social_instagram, "https://instagram.com/bakkerij")
        self.assertEqual(self.tenant.social_facebook, "https://facebook.com/bakkerij")
        self.assertEqual(self.tenant.social_tiktok, "https://tiktok.com/@bakkerij")

    def test_post_socials_empty_urls_saves(self) -> None:
        """POST with empty URLs saves successfully (blank=True)."""
        self.client.login(username="teststaff", password="testpass123")

        # First set some URLs
        self.tenant.social_instagram = "https://instagram.com/bakkerij"
        self.tenant.save()

        response = self.client.post(
            "/settings/socials/",
            {
                "social_instagram": "",
                "social_facebook": "",
                "social_tiktok": "",
                "whatsapp_number": "",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.social_instagram, "")


@override_settings(BRANDKIT_ENABLED=True)
class SettingsShippingFeeTest(TestCase):
    """Test shipping fee configuration in bestelproces settings tab."""

    def setUp(self) -> None:
        """Set up test fixtures with shipping product."""
        from decimal import Decimal

        from core.models import Tenant
        from products.models import PriceCategory, Product, ProductPrice, VatCategory

        cache.clear()
        self.client = Client()
        self.user = User.objects.create_user(
            username="teststaff",
            email="staff@test.com",
            password="testpass123",
            is_staff=True,
        )
        self.tenant = Tenant.load()
        self.tenant.name = "Test Bakkerij"
        self.tenant.slug = "test-bakkerij"
        self.tenant.domain = "test.example.com"
        self.tenant.domain_verified = True
        self.tenant.order_prefix = "TST"
        self.tenant.save()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        BrandKit.objects.all().delete()
        BrandKit.objects.create(
            tenant=self.tenant, color_accent="#c9a961", app_title="Test Bakkerij"
        )
        self.bo_host = self.tenant.get_backoffice_domain()

        self.vat, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="hoog", defaults={"name": "Hoog", "rate": Decimal("21.00")}
        )
        self.retail, _ = PriceCategory.objects.get_or_create(
            slug="retail", defaults={"name": "Retail", "tenant": self.tenant}
        )
        self.shipping_product = Product.objects.create(
            name="Verzendkosten",
            sku="SHIP-TEST",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat,
            tenant=self.tenant,
        )
        self.shipping_price = ProductPrice.objects.create(
            product=self.shipping_product,
            category=self.retail,
            price=Decimal("6.95"),
        )

    def tearDown(self) -> None:
        cache.clear()

    def test_get_bestelproces_shows_shipping_fee_amount(self) -> None:
        """GET bestelproces shows the shipping fee amount from ProductPrice."""
        self.client.login(username="teststaff", password="testpass123")
        response = self.client.get("/settings/bestelproces/", HTTP_HOST=self.bo_host)
        self.assertEqual(response.status_code, 200)
        # Opgeslagen 6,95 excl, de bakker ziet incl 21%: 8,41.
        self.assertContains(response, 'value="8,41"')
        self.assertContains(response, "Verzendkosten per bestelling bij bezorging.")

    def test_get_bestelproces_shows_free_shipping_threshold(self) -> None:
        """GET bestelproces shows the free shipping threshold."""
        from decimal import Decimal

        self.tenant.free_shipping_threshold = Decimal("50.00")
        self.tenant.save()

        self.client.login(username="teststaff", password="testpass123")
        response = self.client.get("/settings/bestelproces/", HTTP_HOST=self.bo_host)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="50,00"')

    def test_post_shipping_fee_updates_product_price(self) -> None:
        """POST with shipping_fee_amount updates the ProductPrice."""
        from decimal import Decimal

        self.client.login(username="teststaff", password="testpass123")
        self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "pickup_and_delivery",
                "order_cutoff_days": "1",
                "shipping_fee_amount": "8.50",
            },
            HTTP_HOST=self.bo_host,
        )

        # 8,50 is incl 21%; opgeslagen excl (ADR-0006).
        self.shipping_price.refresh_from_db()
        self.assertEqual(self.shipping_price.price, Decimal("7.024793"))

    def test_post_free_shipping_threshold_updates_tenant(self) -> None:
        """POST with free_shipping_threshold updates Tenant."""
        from decimal import Decimal

        from core.models import Tenant

        self.client.login(username="teststaff", password="testpass123")
        self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "pickup_and_delivery",
                "order_cutoff_days": "1",
                "free_shipping_threshold": "35,00",
            },
            HTTP_HOST=self.bo_host,
        )

        tenant = Tenant.objects.get(pk=self.tenant.pk)
        self.assertEqual(tenant.free_shipping_threshold, Decimal("35.00"))

    def test_post_empty_threshold_sets_none(self) -> None:
        """POST with empty free_shipping_threshold sets None."""
        from decimal import Decimal

        from core.models import Tenant

        self.tenant.free_shipping_threshold = Decimal("50.00")
        self.tenant.save()

        self.client.login(username="teststaff", password="testpass123")
        self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "pickup_and_delivery",
                "order_cutoff_days": "1",
                "free_shipping_threshold": "",
            },
            HTTP_HOST=self.bo_host,
        )

        tenant = Tenant.objects.get(pk=self.tenant.pk)
        self.assertIsNone(tenant.free_shipping_threshold)

    def test_post_shipping_fee_zero(self) -> None:
        """POST with shipping_fee_amount 0.00 sets price to zero."""
        from decimal import Decimal

        self.client.login(username="teststaff", password="testpass123")
        self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "pickup_and_delivery",
                "order_cutoff_days": "1",
                "shipping_fee_amount": "0.00",
            },
            HTTP_HOST=self.bo_host,
        )

        self.shipping_price.refresh_from_db()
        self.assertEqual(self.shipping_price.price, Decimal("0.00"))

    def test_no_shipping_product_get_auto_creates(self) -> None:
        """GET bestelproces without a shipping product auto-creates one."""
        self.shipping_product.is_active = False
        self.shipping_product.save()

        self.client.login(username="teststaff", password="testpass123")
        response = self.client.get("/settings/bestelproces/", HTTP_HOST=self.bo_host)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Geen verzendkostenproduct gevonden")

    def test_no_shipping_product_post_does_not_crash(self) -> None:
        """POST bestelproces without shipping product ignores shipping_fee_amount."""
        from decimal import Decimal

        self.shipping_product.is_active = False
        self.shipping_product.save()

        self.client.login(username="teststaff", password="testpass123")
        response = self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "pickup_and_delivery",
                "order_cutoff_days": "1",
                "shipping_fee_amount": "10.00",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        # Original price should be unchanged
        self.shipping_price.refresh_from_db()
        self.assertEqual(self.shipping_price.price, Decimal("6.95"))

    def test_shipping_product_not_duplicated_on_save(self) -> None:
        """POST does not duplicate the shipping fee product."""
        from products.models import Product

        self.client.login(username="teststaff", password="testpass123")
        self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "pickup_and_delivery",
                "order_cutoff_days": "1",
                "shipping_fee_amount": "9.99",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertEqual(Product.objects.filter(is_shipping_fee=True).count(), 1)

    def test_invalid_shipping_fee_shows_error(self) -> None:
        """POST with invalid shipping_fee_amount shows error toast."""
        from decimal import Decimal

        self.client.login(username="teststaff", password="testpass123")
        response = self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "pickup_and_delivery",
                "order_cutoff_days": "1",
                "shipping_fee_amount": "abc",
            },
            follow=True,
            HTTP_HOST=self.bo_host,
        )

        self.assertContains(response, "Ongeldige waarde voor verzendkosten")
        self.assertNotContains(response, "Instellingen opgeslagen")
        # Price unchanged
        self.shipping_price.refresh_from_db()
        self.assertEqual(self.shipping_price.price, Decimal("6.95"))

    def test_invalid_minimum_order_shows_error(self) -> None:
        """POST with invalid minimum_order_amount shows error toast."""
        self.client.login(username="teststaff", password="testpass123")
        response = self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "pickup_and_delivery",
                "order_cutoff_days": "1",
                "minimum_order_amount": "12,34,56",
            },
            follow=True,
            HTTP_HOST=self.bo_host,
        )

        self.assertContains(response, "Ongeldige waarde voor minimum bestelbedrag")
        self.assertNotContains(response, "Instellingen opgeslagen")

    def test_invalid_threshold_shows_error(self) -> None:
        """POST with invalid free_shipping_threshold shows error toast."""
        self.client.login(username="teststaff", password="testpass123")
        response = self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "pickup_and_delivery",
                "order_cutoff_days": "1",
                "free_shipping_threshold": "nope",
            },
            follow=True,
            HTTP_HOST=self.bo_host,
        )

        self.assertContains(response, "Ongeldige waarde voor gratis verzenddrempel")
        self.assertNotContains(response, "Instellingen opgeslagen")

    def test_valid_comma_decimal_still_works(self) -> None:
        """POST with comma decimal (Dutch format) is parsed correctly."""
        from decimal import Decimal

        self.client.login(username="teststaff", password="testpass123")
        response = self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "pickup_and_delivery",
                "order_cutoff_days": "1",
                "shipping_fee_amount": "12,34",
            },
            follow=True,
            HTTP_HOST=self.bo_host,
        )

        self.assertContains(response, "Instellingen opgeslagen")
        self.shipping_price.refresh_from_db()
        # 12,34 incl 21% wordt 10,198347 excl.
        self.assertEqual(self.shipping_price.price, Decimal("10.198347"))

    def test_invalid_field_does_not_block_valid_fields(self) -> None:
        """Invalid decimal in one field doesn't prevent other fields from saving."""
        from decimal import Decimal

        from core.models import Tenant

        self.client.login(username="teststaff", password="testpass123")
        self.client.post(
            "/settings/bestelproces/",
            {
                "fulfilment_mode": "delivery_only",
                "order_cutoff_days": "1",
                "shipping_fee_amount": "abc",
                "minimum_order_amount": "25,00",
            },
            follow=True,
            HTTP_HOST=self.bo_host,
        )

        # Valid minimum_order_amount should be saved
        tenant = Tenant.objects.get(pk=self.tenant.pk)
        self.assertEqual(tenant.minimum_order_amount, Decimal("25.00"))
        # Invalid shipping fee should be unchanged
        self.shipping_price.refresh_from_db()
        self.assertEqual(self.shipping_price.price, Decimal("6.95"))
        # fulfilment_mode should also be saved
        self.assertEqual(tenant.fulfilment_mode, "delivery_only")


@override_settings(BRANDKIT_ENABLED=True)
class SettingsHeroImageTest(TempMediaMixin, TestCase):
    """Test hero image upload in uitstraling settings tab."""

    def setUp(self) -> None:
        cache.clear()
        self.client = Client()
        self.user = User.objects.create_user(
            username="teststaff",
            email="staff@test.com",
            password="testpass123",
            is_staff=True,
        )
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            pk=1,
            name="Test Bakkerij",
            slug="test-bakkerij",
            domain="test.example.com",
            domain_verified=True,
            order_prefix="TST",
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        BrandKit.objects.all().delete()
        self.brandkit = BrandKit.objects.create(
            tenant=self.tenant,
            color_accent="#c9a961",
            app_title="Test Bakkerij",
        )
        self.bo_host = self.tenant.get_backoffice_domain()

    def tearDown(self) -> None:
        cache.clear()

    @staticmethod
    def _make_image(width: int = 200, height: int = 150, fmt: str = "JPEG") -> SimpleUploadedFile:
        from io import BytesIO

        from PIL import Image

        img = Image.new("RGB", (width, height), color="red")
        buf = BytesIO()
        img.save(buf, format=fmt)
        buf.seek(0)
        ext = "jpg" if fmt == "JPEG" else "png"
        return SimpleUploadedFile(
            name=f"hero.{ext}",
            content=buf.read(),
            content_type=f"image/{'jpeg' if fmt == 'JPEG' else 'png'}",
        )

    def test_post_hero_image_upload(self) -> None:
        """POST with hero_image file saves it to BrandKit."""
        self.client.login(username="teststaff", password="testpass123")
        upload = self._make_image()

        response = self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": "#c9a961",
                "font_preset": "artisan",
                "hero_image": upload,
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertTrue(self.brandkit.hero_image)

    def test_post_clear_hero_image(self) -> None:
        """POST with clear_hero_image removes the image."""
        upload = self._make_image()
        self.brandkit.hero_image = upload
        self.brandkit.save()
        cache.clear()
        self.assertTrue(self.brandkit.hero_image)

        self.client.login(username="teststaff", password="testpass123")
        response = self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": "#c9a961",
                "font_preset": "artisan",
                "clear_hero_image": "on",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertFalse(self.brandkit.hero_image)

    def test_post_without_hero_image_preserves_existing(self) -> None:
        """POST without hero_image file does not clear existing image."""
        upload = self._make_image()
        self.brandkit.hero_image = upload
        self.brandkit.save()
        cache.clear()
        original_name = self.brandkit.hero_image.name

        self.client.login(username="teststaff", password="testpass123")
        self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": "#c9a961",
                "font_preset": "artisan",
            },
            HTTP_HOST=self.bo_host,
        )

        self.brandkit.refresh_from_db()
        self.assertTrue(self.brandkit.hero_image)
        self.assertEqual(self.brandkit.hero_image.name, original_name)

    def test_get_uitstraling_shows_hero_preview(self) -> None:
        """GET uitstraling shows hero image preview when image exists."""
        upload = self._make_image()
        self.brandkit.hero_image = upload
        self.brandkit.save()
        cache.clear()

        self.client.login(username="teststaff", password="testpass123")
        response = self.client.get("/settings/uitstraling/", HTTP_HOST=self.bo_host)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.brandkit.hero_image.url)

    def test_get_uitstraling_no_hero_no_preview(self) -> None:
        """GET uitstraling without hero image shows no preview."""
        self.client.login(username="teststaff", password="testpass123")
        response = self.client.get("/settings/uitstraling/", HTTP_HOST=self.bo_host)

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "clear_hero_image")
        self.assertContains(response, "Hero afbeelding")

    def test_hero_image_resized_to_max_1920(self) -> None:
        """Large hero image is resized to max 1920px."""
        from PIL import Image

        upload = self._make_image(width=3840, height=2160)

        self.client.login(username="teststaff", password="testpass123")
        self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": "#c9a961",
                "font_preset": "artisan",
                "hero_image": upload,
            },
            HTTP_HOST=self.bo_host,
        )

        self.brandkit.refresh_from_db()
        self.assertTrue(self.brandkit.hero_image)
        img = Image.open(self.brandkit.hero_image)
        self.assertLessEqual(max(img.size), 1920)

    def test_hero_image_invalid_file_shows_error(self) -> None:
        """Uploading an invalid file shows error message."""
        self.client.login(username="teststaff", password="testpass123")
        bad_file = SimpleUploadedFile(
            name="bad.jpg",
            content=b"this is not an image",
            content_type="image/jpeg",
        )

        response = self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": "#c9a961",
                "font_preset": "artisan",
                "hero_image": bad_file,
            },
            follow=True,
            HTTP_HOST=self.bo_host,
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        error_messages = [str(m) for m in messages_list if m.level_tag == "error"]
        # hero_image is nu een ImageField: Pillow weigert de niet-afbeelding aan de
        # buitendeur (form ongeldig), dus er verschijnt een veldfout-melding.
        self.assertTrue(error_messages, "verwacht een foutmelding voor de ongeldige afbeelding")


@override_settings(BRANDKIT_ENABLED=True)
class SettingsThanksVideoTest(TempMediaMixin, TestCase):
    """Test thanks_video + review_url in uitstraling settings tab."""

    def setUp(self) -> None:
        cache.clear()
        self.client = Client()
        self.user = User.objects.create_user(
            username="teststaff",
            email="staff@test.com",
            password="testpass123",
            is_staff=True,
        )
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            pk=1,
            name="Test Bakkerij",
            slug="test-bakkerij",
            domain="test.example.com",
            domain_verified=True,
            order_prefix="TST",
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        BrandKit.objects.all().delete()
        self.brandkit = BrandKit.objects.create(
            tenant=self.tenant,
            color_accent="#c9a961",
            app_title="Test Bakkerij",
        )
        self.bo_host = self.tenant.get_backoffice_domain()

    def tearDown(self) -> None:
        cache.clear()

    @staticmethod
    def _make_video() -> SimpleUploadedFile:
        return SimpleUploadedFile(
            name="bedankt.mp4",
            content=b"\x00\x00\x00\x18ftypisom" + b"\x00" * 1012,
            content_type="video/mp4",
        )

    def test_post_thanks_video_upload(self) -> None:
        """POST with thanks_video file saves it to BrandKit."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": "#c9a961",
                "font_preset": "artisan",
                "thanks_video": self._make_video(),
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertTrue(self.brandkit.thanks_video)

    def test_post_clear_thanks_video(self) -> None:
        """POST with clear_thanks_video removes the video."""
        self.brandkit.thanks_video = self._make_video()
        self.brandkit.save()
        cache.clear()
        self.assertTrue(self.brandkit.thanks_video)

        self.client.login(username="teststaff", password="testpass123")
        response = self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": "#c9a961",
                "font_preset": "artisan",
                "clear_thanks_video": "on",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertFalse(self.brandkit.thanks_video)

    def test_post_review_url_saves(self) -> None:
        """POST with review_url saves it to BrandKit."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": "#c9a961",
                "font_preset": "artisan",
                "review_url": "https://g.page/r/abc123/review",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertEqual(self.brandkit.review_url, "https://g.page/r/abc123/review")

    def test_post_invalid_video_shows_error_and_does_not_save(self) -> None:
        """POST with wrong file type shows error; nothing saved."""
        self.client.login(username="teststaff", password="testpass123")
        bad_file = SimpleUploadedFile(
            name="virus.exe",
            content=b"\x00" * 1024,
            content_type="text/plain",
        )

        response = self.client.post(
            "/settings/uitstraling/",
            {
                "color_accent": "#c9a961",
                "font_preset": "artisan",
                "thanks_video": bad_file,
            },
            follow=True,
            HTTP_HOST=self.bo_host,
        )

        self.assertEqual(response.status_code, 200)
        messages_list = list(response.context["messages"])
        error_messages = [str(m) for m in messages_list if m.level_tag == "error"]
        self.assertTrue(any("mp4" in msg for msg in error_messages))
        self.assertNotContains(response, "Instellingen opgeslagen")
        self.brandkit.refresh_from_db()
        self.assertFalse(self.brandkit.thanks_video)

    def test_get_uitstraling_shows_kassa_card(self) -> None:
        """GET uitstraling shows the kassa bedankpagina fields."""
        self.client.login(username="teststaff", password="testpass123")
        response = self.client.get("/settings/uitstraling/", HTTP_HOST=self.bo_host)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Bedank-filmpje (webshop + kassa)")
        self.assertContains(response, "Reviewlink")

    def test_review_hint_shows_google_fallback_when_linked(self) -> None:
        """Met Google Reviews-koppeling toont de hint de automatische fallback."""
        self.tenant.google_place_id = "ChIJabc123"
        self.tenant.save()

        self.client.login(username="teststaff", password="testpass123")
        response = self.client.get("/settings/uitstraling/", HTTP_HOST=self.bo_host)

        self.assertContains(response, "Google Reviews-koppeling")
        self.assertNotContains(response, "Leeg = geen review-knop")

    def test_review_hint_without_google_koppeling(self) -> None:
        """Zonder koppeling toont de hint 'geen review-knop' + tip."""
        self.client.login(username="teststaff", password="testpass123")
        response = self.client.get("/settings/uitstraling/", HTTP_HOST=self.bo_host)

        self.assertContains(response, "Leeg = geen review-knop op de bedankpagina")


@override_settings(BRANDKIT_ENABLED=True)
class SettingsAboutImageTest(TempMediaMixin, TestCase):
    """Test about image upload in teksten settings tab."""

    def setUp(self) -> None:
        cache.clear()
        self.client = Client()
        self.user = User.objects.create_user(
            username="teststaff",
            email="staff@test.com",
            password="testpass123",
            is_staff=True,
        )
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            pk=1,
            name="Test Bakkerij",
            slug="test-bakkerij",
            domain="test.example.com",
            domain_verified=True,
            order_prefix="TST",
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        BrandKit.objects.all().delete()
        self.brandkit = BrandKit.objects.create(
            tenant=self.tenant,
            color_accent="#c9a961",
            app_title="Test Bakkerij",
        )
        self.bo_host = self.tenant.get_backoffice_domain()

    def tearDown(self) -> None:
        cache.clear()

    @staticmethod
    def _make_image(width: int = 200, height: int = 150) -> SimpleUploadedFile:
        from io import BytesIO

        from PIL import Image

        img = Image.new("RGB", (width, height), color="blue")
        buf = BytesIO()
        img.save(buf, format="JPEG")
        buf.seek(0)
        return SimpleUploadedFile(
            name="about.jpg",
            content=buf.read(),
            content_type="image/jpeg",
        )

    def test_post_about_image_upload(self) -> None:
        """POST with about_image file saves it to BrandKit."""
        self.client.login(username="teststaff", password="testpass123")
        upload = self._make_image()

        response = self.client.post(
            "/settings/teksten/",
            {
                "action": "save_texts",
                "hero_title": "",
                "app_title": "",
                "tagline": "",
                "about_text": "Wij bakken al sinds 1987.",
                "about_photo_caption": "Sinds 1987",
                "about_heading": "Ons verhaal",
                "about_link_url": "",
                "about_link_text": "",
                "cancellation_message": "",
                "about_image": upload,
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertTrue(self.brandkit.about_image)
        self.assertEqual(self.brandkit.about_heading, "Ons verhaal")
        self.assertEqual(self.brandkit.about_photo_caption, "Sinds 1987")

    def test_post_clear_about_image(self) -> None:
        """POST with clear_about_image removes the image."""
        upload = self._make_image()
        self.brandkit.about_image = upload
        self.brandkit.save()
        cache.clear()
        self.assertTrue(self.brandkit.about_image)

        self.client.login(username="teststaff", password="testpass123")
        response = self.client.post(
            "/settings/teksten/",
            {
                "action": "save_texts",
                "hero_title": "",
                "app_title": "",
                "tagline": "",
                "about_text": "",
                "about_photo_caption": "",
                "about_heading": "",
                "about_link_url": "",
                "about_link_text": "",
                "cancellation_message": "",
                "clear_about_image": "on",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertFalse(self.brandkit.about_image)

    def test_post_about_text_fields_save(self) -> None:
        """POST saves all about text fields."""
        self.client.login(username="teststaff", password="testpass123")

        response = self.client.post(
            "/settings/teksten/",
            {
                "action": "save_texts",
                "hero_title": "",
                "app_title": "",
                "tagline": "",
                "about_text": "Onze bakkerij.",
                "about_photo_caption": "Ambachtelijk",
                "about_heading": "Over ons",
                "about_link_url": "https://example.com/over-ons",
                "about_link_text": "Lees meer",
                "cancellation_message": "",
            },
            HTTP_HOST=self.bo_host,
        )

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertEqual(self.brandkit.about_text, "Onze bakkerij.")
        self.assertEqual(self.brandkit.about_photo_caption, "Ambachtelijk")
        self.assertEqual(self.brandkit.about_heading, "Over ons")
        self.assertEqual(self.brandkit.about_link_url, "https://example.com/over-ons")
        self.assertEqual(self.brandkit.about_link_text, "Lees meer")


@override_settings(BRANDKIT_ENABLED=True)
class SettingsWelcomeImageTest(TempMediaMixin, TestCase):
    """Test welcome_image upload in teksten settings tab."""

    def setUp(self) -> None:
        cache.clear()
        self.client = Client()
        self.user = User.objects.create_user(
            username="teststaff",
            email="staff@test.com",
            password="testpass123",
            is_staff=True,
        )
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            pk=1,
            name="Test Bakkerij",
            slug="test-bakkerij",
            domain="test.example.com",
            domain_verified=True,
            order_prefix="TST",
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        BrandKit.objects.all().delete()
        self.brandkit = BrandKit.objects.create(
            tenant=self.tenant,
            color_accent="#c9a961",
            app_title="Test Bakkerij",
        )
        self.bo_host = self.tenant.get_backoffice_domain()

    def tearDown(self) -> None:
        cache.clear()

    @staticmethod
    def _make_image(width: int = 200, height: int = 150) -> SimpleUploadedFile:
        from io import BytesIO

        from PIL import Image

        img = Image.new("RGB", (width, height), color="green")
        buf = BytesIO()
        img.save(buf, format="JPEG")
        buf.seek(0)
        return SimpleUploadedFile(
            name="welcome.jpg",
            content=buf.read(),
            content_type="image/jpeg",
        )

    def _post_teksten(self, extra: dict[str, object] | None = None) -> Any:
        """POST to /settings/teksten/ with default fields + extras."""
        data: dict[str, object] = {
            "action": "save_texts",
            "hero_title": "",
            "app_title": "",
            "tagline": "",
            "about_text": "",
            "about_photo_caption": "",
            "about_heading": "",
            "about_link_url": "",
            "about_link_text": "",
            "order_welcome_line1": "",
            "order_welcome_line2": "",
            "order_welcome_line3": "",
            "cancellation_message": "",
        }
        if extra:
            data.update(extra)
        return self.client.post("/settings/teksten/", data, HTTP_HOST=self.bo_host)

    def test_post_welcome_image_upload(self) -> None:
        """POST with welcome_image file saves it to BrandKit."""
        self.client.login(username="teststaff", password="testpass123")
        upload = self._make_image()

        response = self._post_teksten({"welcome_image": upload})

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertTrue(self.brandkit.welcome_image)

    def test_post_clear_welcome_image(self) -> None:
        """POST with clear_welcome_image removes the image."""
        upload = self._make_image()
        self.brandkit.welcome_image = upload
        self.brandkit.save()
        cache.clear()
        self.assertTrue(self.brandkit.welcome_image)

        self.client.login(username="teststaff", password="testpass123")
        response = self._post_teksten({"clear_welcome_image": "on"})

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertFalse(self.brandkit.welcome_image)

    def test_post_without_welcome_image_is_valid(self) -> None:
        """POST without welcome_image does not break anything."""
        self.client.login(username="teststaff", password="testpass123")
        response = self._post_teksten()

        self.assertIn(response.status_code, [200, 302])
        self.brandkit.refresh_from_db()
        self.assertFalse(self.brandkit.welcome_image)


@override_settings(BRANDKIT_ENABLED=True)
class AdminOverrideIntegrationTest(TestCase):
    """Test the admin override functionality."""

    def setUp(self) -> None:
        """Set up test fixtures."""
        cache.clear()
        self.client = Client()
        self.admin_user = User.objects.create_superuser(
            username="admin",
            email="admin@test.com",
            password="adminpass123",
        )
        self.tenant = Tenant.load()
        BrandKit.objects.all().delete()
        self.brandkit = BrandKit.objects.create(
            tenant=self.tenant,
            color_accent="#c9a961",
            app_title="Test Bakkerij",
        )

    def tearDown(self) -> None:
        """Clean up after each test."""
        cache.clear()

    def test_admin_can_access_brandkit(self) -> None:
        """Test that admin can access BrandKit change page."""
        self.client.login(username="admin", password="adminpass123")

        response = self.client.get(f"/admin/branding/brandkit/{self.brandkit.pk}/change/")

        self.assertEqual(response.status_code, 200)

    def test_admin_page_shows_calculated_values(self) -> None:
        """Test that admin page displays calculated values."""
        self.client.login(username="admin", password="adminpass123")

        response = self.client.get(f"/admin/branding/brandkit/{self.brandkit.pk}/change/")

        # Should contain "Berekend" labels
        self.assertContains(response, "Berekend")

        # Should show color swatches
        expected_palette = derive_palette("#c9a961")
        self.assertContains(response, expected_palette["accent_light"])

    def test_admin_save_override_works(self) -> None:
        """Test that saving override through admin works via direct model update."""
        # Test via model instead of admin form (avoids form field complexity)
        # The admin just provides UI - the actual save logic is in the model

        # Use a dark color that meets contrast requirements
        override_color = "#2a4b6e"

        # Update via model
        self.brandkit.color_text_accent = override_color
        self.brandkit.save()

        # Verify override saved (may be slightly adjusted for contrast)
        self.brandkit.refresh_from_db()
        self.assertIsNotNone(self.brandkit.color_text_accent)

        # Verify tokens reflect the override
        cache.clear()
        tokens = get_color_tokens(Tenant.load())
        expected_palette = derive_palette("#c9a961")

        # The text_accent should be different from derived
        self.assertNotEqual(tokens["text_accent"], expected_palette["text_accent"])
