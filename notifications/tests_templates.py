"""Tests for base email template and reusable components."""

from __future__ import annotations

import re
from typing import Any

from django.template.loader import render_to_string
from django.test import TestCase


def _base_context() -> dict[str, Any]:
    """Minimal context with all K5 tokens for base_email.html."""
    return {
        "subject": "Test Subject",
        "preheader": "Test preheader text",
        # K5 color tokens
        "accent": "#c9a961",
        "accent_light": "#e8d9a8",
        "bg": "#f5f0e8",
        "bg_light": "#faf8f4",
        "bg_dark": "#e8e0d0",
        "text": "#2d2a26",
        "text_light": "#6b6560",
        "text_accent": "#1a1816",
        "button": "#c9a961",
        "button_hover": "#b89850",
        "button_text": "#ffffff",
        "border": "#d4cdc0",
        "border_light": "#e8e2d8",
        "success": "#6b8e5a",
        "warning": "#d4a574",
        "danger": "#c17a6b",
        "success_tint": "#eef3eb",
        "warning_tint": "#faf3ec",
        "danger_tint": "#f8efed",
        # Footer
        "footer_bg": "#2d2a26",
        "footer_text": "#e8e2d8",
        "footer_accent": "#e8d9a8",
        # Fonts
        "font_heading": "Georgia, 'Times New Roman', serif",
        "font_body": "-apple-system, 'Segoe UI', Roboto, Helvetica, sans-serif",
        "google_fonts_import_url": "",
        # Order + tenant
        "bakkerij_naam": "Test Bakkerij",
        "tenant_address": "Dorpsstraat 1",
        "tenant_city": "Utrecht",
        "contact_phone": "+31612345678",
        "contact_email": "info@testbakkerij.nl",
        "logo_url": "",
        "current_year": "2026",
    }


class BaseEmailTemplateTests(TestCase):
    """Tests for emails/base_email.html."""

    def test_renders_without_content_blocks(self) -> None:
        """Base template renders without any content blocks filled."""
        html = render_to_string("emails/base_email.html", _base_context())
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 0)

    def test_header_uses_accent_background(self) -> None:
        """Header background uses the accent color token."""
        ctx = _base_context()
        html = render_to_string("emails/base_email.html", ctx)
        self.assertIn(f'background-color: {ctx["accent"]}', html)

    def test_footer_uses_accent_light(self) -> None:
        """Footer background uses the accent_light token."""
        ctx = _base_context()
        html = render_to_string("emails/base_email.html", ctx)
        self.assertIn(f'background-color: {ctx["accent_light"]}', html)

    def test_no_google_fonts_import_when_url_set(self) -> None:
        """Base template does not import Google Fonts even when URL is provided."""
        ctx = _base_context()
        ctx["google_fonts_import_url"] = (
            "https://fonts.googleapis.com/css2?family=Playfair+Display:wght@400;700&display=swap"
        )
        html = render_to_string("emails/base_email.html", ctx)
        self.assertNotIn("@import url(", html)

    def test_no_google_fonts_import_when_url_empty(self) -> None:
        """Base template has no @import when google_fonts_import_url is empty."""
        ctx = _base_context()
        ctx["google_fonts_import_url"] = ""
        html = render_to_string("emails/base_email.html", ctx)
        self.assertNotIn("@import url(", html)

    def test_no_hardcoded_hex_colors(self) -> None:
        """Base template source contains no hardcoded hex color values."""
        import pathlib

        template_path = (
            pathlib.Path(__file__).resolve().parent.parent
            / "templates"
            / "emails"
            / "base_email.html"
        )
        source = template_path.read_text()
        # Find hex patterns that are NOT inside {{ }} template tags
        # Remove all template tags first to avoid false positives
        cleaned = re.sub(r"\{\{.*?\}\}", "", source)
        cleaned = re.sub(r"\{%.*?%\}", "", cleaned)
        hex_matches = re.findall(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?\b", cleaned)
        self.assertEqual(
            hex_matches,
            [],
            f"Found hardcoded hex colors in base_email.html: {hex_matches}",
        )

    def test_contains_preheader(self) -> None:
        """Base template contains preheader text."""
        ctx = _base_context()
        html = render_to_string("emails/base_email.html", ctx)
        self.assertIn("Test preheader text", html)

    def test_contains_color_scheme_meta(self) -> None:
        """Base template contains color-scheme meta tag."""
        html = render_to_string("emails/base_email.html", _base_context())
        self.assertIn('name="color-scheme"', html)
        self.assertIn("light dark", html)

    def test_contains_mso_conditional(self) -> None:
        """Base template contains MSO conditional for Outlook."""
        html = render_to_string("emails/base_email.html", _base_context())
        self.assertIn("<!--[if mso]>", html)

    def test_footer_contains_bakery_info(self) -> None:
        """Footer contains bakery name, address, phone, and email."""
        ctx = _base_context()
        html = render_to_string("emails/base_email.html", ctx)
        self.assertIn("Test Bakkerij", html)
        self.assertIn("Dorpsstraat 1", html)
        self.assertIn("Utrecht", html)
        self.assertIn("+31612345678", html)
        self.assertIn("info@testbakkerij.nl", html)

    def test_shows_bakkerij_naam_when_no_logo(self) -> None:
        """Header shows bakkerij_naam as text when logo_url is empty."""
        ctx = _base_context()
        ctx["logo_url"] = ""
        html = render_to_string("emails/base_email.html", ctx)
        # Should contain the bakery name in a span (not img)
        self.assertIn("Test Bakkerij", html)
        self.assertNotIn("<img", html)


class StatusBannerComponentTests(TestCase):
    """Tests for emails/components/_status_banner.html."""

    def test_renders_with_banner_text_and_color(self) -> None:
        """Status banner renders with banner_text and banner_color."""
        ctx = _base_context()
        ctx.update(
            {
                "banner_text": "Bestelling bevestigd",
                "banner_color": "#6b8e5a",
                "banner_tint": "#eef3eb",
            }
        )
        html = render_to_string("emails/components/_status_banner.html", ctx)
        self.assertIn("Bestelling bevestigd", html)
        self.assertIn("#6b8e5a", html)
        self.assertIn("#eef3eb", html)


class CtaButtonComponentTests(TestCase):
    """Tests for emails/components/_cta_button.html."""

    def test_renders_with_cta_url_and_text(self) -> None:
        """CTA button renders with cta_url and cta_text."""
        ctx = _base_context()
        ctx.update(
            {
                "cta_url": "https://example.com/order/123",
                "cta_text": "Bekijk je bestelling",
            }
        )
        html = render_to_string("emails/components/_cta_button.html", ctx)
        self.assertIn("https://example.com/order/123", html)
        self.assertIn("Bekijk je bestelling", html)
        self.assertIn(ctx["button"], html)


class ProductRowsComponentTests(TestCase):
    """Tests for emails/components/_product_rows.html."""

    def test_renders_order_lines(self) -> None:
        """Product rows component renders order lines correctly."""
        ctx = _base_context()
        ctx["order_lines"] = [
            {"product_name": "Croissant", "quantity": 3, "line_total": "7.50"},
            {"product_name": "Brood", "quantity": 1, "line_total": "4.00"},
        ]
        html = render_to_string("emails/components/_product_rows.html", ctx)
        self.assertIn("Croissant", html)
        self.assertIn("Brood", html)
        self.assertIn("3&nbsp;x", html)
        self.assertIn("7.50", html)
        self.assertIn("4.00", html)

    def test_strikethrough_adds_line_through(self) -> None:
        """Product rows with strikethrough=True contain line-through style."""
        ctx = _base_context()
        ctx["order_lines"] = [
            {"product_name": "Croissant", "quantity": 1, "line_total": "2.50"},
        ]
        ctx["strikethrough"] = True
        html = render_to_string("emails/components/_product_rows.html", ctx)
        self.assertIn("line-through", html)

    def test_no_strikethrough_by_default(self) -> None:
        """Product rows without strikethrough do not contain line-through."""
        ctx = _base_context()
        ctx["order_lines"] = [
            {"product_name": "Croissant", "quantity": 1, "line_total": "2.50"},
        ]
        html = render_to_string("emails/components/_product_rows.html", ctx)
        self.assertNotIn("line-through", html)


class PickupBlockComponentTests(TestCase):
    """Tests for emails/components/_pickup_block.html."""

    def test_renders_with_pickup_info(self) -> None:
        """Pickup block renders with pickup_location and pickup_date."""
        ctx = _base_context()
        ctx.update(
            {
                "pickup_location": "Winkel Centrum",
                "pickup_date": "15-03-2026",
            }
        )
        html = render_to_string("emails/components/_pickup_block.html", ctx)
        self.assertIn("Winkel Centrum", html)
        self.assertIn("15-03-2026", html)

    def test_renders_with_google_maps_url(self) -> None:
        """Pickup block shows Google Maps link when google_maps_url is provided."""
        ctx = _base_context()
        ctx.update(
            {
                "pickup_location": "Winkel Centrum",
                "pickup_date": "15-03-2026",
                "google_maps_url": "https://www.google.com/maps/search/?api=1&query=Dorpsstraat+1",
            }
        )
        html = render_to_string("emails/components/_pickup_block.html", ctx)
        self.assertIn("Google Maps", html)
        self.assertIn("https://www.google.com/maps/search/", html)

    def test_renders_without_google_maps_url(self) -> None:
        """Pickup block does not show Google Maps link when url is absent."""
        ctx = _base_context()
        ctx.update(
            {
                "pickup_location": "Winkel Centrum",
                "pickup_date": "15-03-2026",
            }
        )
        html = render_to_string("emails/components/_pickup_block.html", ctx)
        self.assertNotIn("Google Maps", html)
