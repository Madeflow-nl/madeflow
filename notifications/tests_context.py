"""Tests for email context builders."""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from notifications.context import (
    build_email_context,
    build_google_fonts_url,
    get_random_faq_tip,
    tint_color,
)
from orders.models import Order


class TintColorTests(TestCase):
    """Tests for tint_color helper."""

    def test_tint_red_returns_lighter(self) -> None:
        """Tinting red at 0.15 returns a light pinkish hex."""
        result = tint_color("#FF0000", 0.15)
        # 0.15 * 255 + 0.85 * 255 = 255 (R), 0.15 * 0 + 0.85 * 255 ≈ 217 (G, B)
        self.assertTrue(result.startswith("#"))
        self.assertEqual(len(result), 7)
        # R channel stays high, G and B channels increase
        r = int(result[1:3], 16)
        g = int(result[3:5], 16)
        self.assertGreater(r, g)  # still reddish

    def test_tint_always_returns_7_char_hex(self) -> None:
        """tint_color always returns a 7-char hex string."""
        for color in ["#000000", "#ffffff", "#c9a961", "#FF0000", "#abc"]:
            result = tint_color(color, 0.15)
            self.assertEqual(len(result), 7, f"Failed for {color}: got {result}")
            self.assertTrue(result.startswith("#"))

    def test_tint_with_3_char_hex(self) -> None:
        """tint_color handles 3-char hex codes."""
        result = tint_color("#abc", 0.5)
        self.assertEqual(len(result), 7)
        self.assertTrue(result.startswith("#"))

    def test_tint_opacity_1_returns_original(self) -> None:
        """At opacity 1.0, color is unchanged."""
        result = tint_color("#ff0000", 1.0)
        self.assertEqual(result, "#ff0000")

    def test_tint_opacity_0_returns_white(self) -> None:
        """At opacity 0.0, result is white."""
        result = tint_color("#ff0000", 0.0)
        self.assertEqual(result, "#ffffff")


class BuildEmailContextTests(TestCase):
    """Tests for build_email_context main builder."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.name = "Test Bakkerij"
        self.tenant.company_phone = "+31612345678"
        self.tenant.notification_email = "info@test.nl"
        self.tenant.company_city = "Utrecht"
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.color_accent = "#c9a961"
        self.brandkit.font_family_heading = "Georgia, 'Times New Roman', serif"
        self.brandkit.save()

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan Jansen",
            email="jan@example.com",
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

    def test_returns_25_plus_keys(self) -> None:
        """build_email_context returns at least 25 keys."""
        ctx = build_email_context(self.order, self.tenant, self.brandkit)
        self.assertGreaterEqual(len(ctx), 25)

    def test_all_k5_tokens_present_and_nonempty(self) -> None:
        """All K5 color tokens are present and non-empty."""
        ctx = build_email_context(self.order, self.tenant, self.brandkit)
        k5_keys = [
            "accent",
            "accent_light",
            "bg",
            "bg_light",
            "bg_dark",
            "text",
            "text_light",
            "text_accent",
            "button",
            "button_hover",
            "button_text",
            "border",
            "border_light",
            "success",
            "warning",
            "danger",
            "success_tint",
            "warning_tint",
            "danger_tint",
        ]
        for key in k5_keys:
            self.assertIn(key, ctx, f"Missing K5 token: {key}")
            self.assertTrue(ctx[key], f"Empty K5 token: {key}")

    def test_footer_text_from_border_light(self) -> None:
        """footer_text comes from color_border_light (J)."""
        ctx = build_email_context(self.order, self.tenant, self.brandkit)
        expected = self.brandkit.get_effective_color("color_text_light")
        self.assertEqual(ctx["footer_text"], expected)

    def test_voornaam_extracted(self) -> None:
        """voornaam is first word of customer name."""
        ctx = build_email_context(self.order, self.tenant, self.brandkit)
        self.assertEqual(ctx["voornaam"], "Jan")

    def test_bakkerij_naam(self) -> None:
        """bakkerij_naam comes from tenant name."""
        ctx = build_email_context(self.order, self.tenant, self.brandkit)
        self.assertEqual(ctx["bakkerij_naam"], "Test Bakkerij")

    def test_current_year(self) -> None:
        """current_year is present."""
        ctx = build_email_context(self.order, self.tenant, self.brandkit)
        self.assertEqual(ctx["current_year"], timezone.now().year)


class GoogleFontsUrlTests(TestCase):
    """Tests for build_google_fonts_url."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

    def test_custom_font_returns_url(self) -> None:
        """Custom heading font returns Google Fonts URL."""
        brandkit = BrandKit.load(self.tenant)
        brandkit.font_family_heading = "'Playfair Display', serif"
        result = build_google_fonts_url(brandkit)
        self.assertIn("Playfair", result)
        self.assertIn("fonts.googleapis.com", result)

    def test_system_font_returns_empty(self) -> None:
        """System/generic heading font returns empty string."""
        brandkit = BrandKit.load(self.tenant)
        brandkit.font_family_heading = "Georgia, 'Times New Roman', serif"
        result = build_google_fonts_url(brandkit)
        self.assertEqual(result, "")

    def test_empty_heading_returns_empty(self) -> None:
        """Empty heading font returns empty string."""
        brandkit = BrandKit.load(self.tenant)
        brandkit.font_family_heading = ""
        result = build_google_fonts_url(brandkit)
        self.assertEqual(result, "")


class GetRandomFaqTipTests(TestCase):
    """Tests for get_random_faq_tip."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

    def test_returns_none_when_no_faqs(self) -> None:
        """Returns None when there are no active FAQ items."""
        from shop.models import FaqItem

        FaqItem.objects.filter(tenant=self.tenant).delete()
        result = get_random_faq_tip(self.tenant, order_pk=1)
        self.assertIsNone(result)

    def test_returns_dict_with_question_key(self) -> None:
        """Returns a dict with 'question' key when FAQs exist."""
        from shop.models import FaqItem

        FaqItem.objects.create(
            tenant=self.tenant,
            question="Hoe laat kan ik afhalen?",
            answer="Tussen 8:00 en 17:00.",
            is_active=True,
        )
        result = get_random_faq_tip(self.tenant, order_pk=1)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertIn("question", result)

    def test_deterministic_on_order_pk(self) -> None:
        """Same order_pk always returns the same FAQ."""
        from shop.models import FaqItem

        FaqItem.objects.create(
            tenant=self.tenant,
            question="FAQ 1",
            answer="A1",
            is_active=True,
        )
        FaqItem.objects.create(
            tenant=self.tenant,
            question="FAQ 2",
            answer="A2",
            is_active=True,
        )
        result_a = get_random_faq_tip(self.tenant, order_pk=42)
        result_b = get_random_faq_tip(self.tenant, order_pk=42)
        self.assertEqual(result_a, result_b)
