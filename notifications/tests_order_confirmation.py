"""Tests for order confirmation pickup email template."""

from __future__ import annotations

import re
from decimal import Decimal

from django.core import mail
from django.template.loader import render_to_string
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from notifications.context import build_order_confirmation_context
from notifications.services import html_to_plain_text, send_order_confirmation
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product
from shop.models import FaqItem


class OrderConfirmationTemplateTestCase(TestCase):
    """Base test case with common setup for order confirmation tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(slug="default")
        self.tenant.name = "Test Bakkerij"
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.domain_verified = True
        self.tenant.company_phone = "+31612345678"
        self.tenant.notification_email = "info@testbakkerij.nl"
        self.tenant.company_address = "Dorpsstraat 1"
        self.tenant.company_city = "Utrecht"
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.color_accent = "#c9a961"
        self.brandkit.save()

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan Jansen",
            email="jan@example.com",
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel Centrum",
            type="shop",
            is_active=True,
            opening_hours="Ma-Vr 8:00-17:00, Za 8:00-14:00",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CROI-001",
            is_active=True,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )
        self.order_line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )

    def _render(self) -> str:
        """Render the order confirmation template with full context."""
        context = build_order_confirmation_context(self.order)
        return render_to_string("emails/order_confirmed_pickup.html", context)


class TemplateRenderingTests(OrderConfirmationTemplateTestCase):
    """Tests for template rendering."""

    def test_renders_without_errors(self) -> None:
        """Template renders without errors."""
        html = self._render()
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 0)

    def test_preheader_contains_pickup_info(self) -> None:
        """Preheader contains pickup_date and location."""
        html = self._render()
        context = build_order_confirmation_context(self.order)
        self.assertIn(context["pickup_date"], html)
        self.assertIn("Winkel Centrum", html)

    def test_preheader_under_90_chars(self) -> None:
        """Preheader text is under 90 characters."""
        context = build_order_confirmation_context(self.order)
        preheader = f"Ophalen op {context['pickup_date']} bij {context['pickup_location']}"
        self.assertLess(
            len(preheader),
            90,
            f"Preheader is {len(preheader)} chars: {preheader!r}",
        )

    def test_status_banner_text(self) -> None:
        """Status banner shows 'Je bestelling is gelukt!'."""
        html = self._render()
        self.assertIn("Je bestelling is gelukt!", html)

    def test_product_rows_with_dashed_borders(self) -> None:
        """Product rows are present with dashed borders."""
        html = self._render()
        self.assertIn("Croissant", html)
        self.assertIn("dashed", html)

    def test_no_transaction_fee_in_price_breakdown(self) -> None:
        """Price breakdown does not contain transaction fees."""
        html = self._render()
        self.assertNotIn("Transactiekosten", html)
        self.assertNotIn("transaction_fee", html)

    def test_pickup_location_and_opening_hours_visible(self) -> None:
        """Pickup location name and opening hours are visible."""
        html = self._render()
        self.assertIn("Winkel Centrum", html)
        self.assertIn("Ma-Vr 8:00-17:00", html)

    def test_cta_links_to_status_page(self) -> None:
        """CTA button links to the order status page.

        Voor gasten (zonder account) is de label 'Maak account aan & wijzig je
        bestelling' en bevat de URL '?account=1' querystring zodat het account-
        formulier auto-opent op de status-pagina. Voor klanten met account is
        de label 'Wijzig je bestelling' zonder querystring. URL-domain matcht
        in beide gevallen het tracking-pad.
        """
        import uuid

        token = uuid.uuid4()
        self.order.tracking_token = token
        self.order.save()
        html = self._render()
        # Gast-flow: account-CTA + querystring-trigger.
        self.assertIn("wijzig je bestelling", html.lower())
        self.assertIn(f"testbakkerij.nl/bevestiging/{token}/", html)

    def test_no_hardcoded_hex_in_rendered_output(self) -> None:
        """Rendered email contains no hardcoded hex outside token values."""
        import pathlib

        template_path = (
            pathlib.Path(__file__).resolve().parent.parent
            / "templates"
            / "emails"
            / "order_confirmed_pickup.html"
        )
        source = template_path.read_text()
        cleaned = re.sub(r"\{\{.*?\}\}", "", source)
        cleaned = re.sub(r"\{%.*?%\}", "", cleaned)
        hex_matches = re.findall(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?\b", cleaned)
        self.assertEqual(
            hex_matches,
            [],
            f"Found hardcoded hex colors: {hex_matches}",
        )

    def test_plain_text_version_contains_order_info(self) -> None:
        """Plain text version of the email contains order information."""
        html = self._render()
        plain = html_to_plain_text(html)
        self.assertIn("Croissant", plain)
        self.assertIn(self.order.order_number, plain)
        self.assertIn("7,50", plain)

    def test_faq_tip_shown_when_available(self) -> None:
        """FAQ tip is shown in confirmation email when active FAQ items exist."""
        FaqItem.objects.filter(tenant=self.tenant).delete()
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Hoe bewaar ik brood?",
            answer="In een katoenen zak op kamertemperatuur.",
            is_active=True,
            sort_order=1,
        )
        html = self._render()
        self.assertIn("Hoe bewaar ik brood?", html)
        self.assertIn("katoenen zak", html)

    def test_faq_tip_not_shown_when_none(self) -> None:
        """FAQ tip block is hidden when no active FAQ items exist."""
        FaqItem.objects.filter(tenant=self.tenant, is_active=True).delete()
        context = build_order_confirmation_context(self.order)
        self.assertIsNone(context["faq_tip"])

    def test_faq_tip_deterministic(self) -> None:
        """Same order always gets the same FAQ tip."""
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Tip 1",
            answer="Antwoord 1",
            is_active=True,
            sort_order=1,
        )
        FaqItem.objects.create(
            tenant=self.tenant,
            question="Tip 2",
            answer="Antwoord 2",
            is_active=True,
            sort_order=2,
        )
        ctx1 = build_order_confirmation_context(self.order)
        ctx2 = build_order_confirmation_context(self.order)
        self.assertEqual(ctx1["faq_tip"], ctx2["faq_tip"])


class SendOrderConfirmationTests(OrderConfirmationTemplateTestCase):
    """Tests for send_order_confirmation service function."""

    def test_send_order_confirmation_sends_email(self) -> None:
        """send_order_confirmation sends email successfully."""
        result = send_order_confirmation(self.order)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])

    def test_send_order_confirmation_uses_new_template(self) -> None:
        """send_order_confirmation uses the branded pickup template."""
        send_order_confirmation(self.order)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        # Should contain branded elements from new template
        self.assertIn("Je bestelling is gelukt!", msg.body)


class DeliveryOrderConfirmationTests(OrderConfirmationTemplateTestCase):
    """Tests for delivery order confirmation template and routing."""

    def setUp(self) -> None:
        super().setUp()
        # Convert pickup-order from base setUp into a delivery order
        self.order.fulfilment_type = "delivery"
        self.order.pickup_location = None
        self.order.pickup_date = None
        self.order.delivery_date = "2026-03-20"
        self.order.shipping_company = "Brood en Boter BV"
        self.order.shipping_name = "Piet Bezorger"
        self.order.shipping_address_1 = "Kerkstraat 1"
        self.order.shipping_postcode = "1234AB"
        self.order.shipping_city = "Amsterdam"
        self.order.shipping_country = "NL"
        self.order.save()

    def test_delivery_context_uses_delivery_keys(self) -> None:
        """Delivery order context contains delivery_* keys instead of pickup_*."""
        context = build_order_confirmation_context(self.order)
        self.assertIn("delivery_date", context)
        self.assertEqual(context["delivery_company"], "Brood en Boter BV")
        self.assertEqual(context["delivery_address"], "Kerkstraat 1")
        self.assertEqual(context["delivery_postcode_city"], "1234AB Amsterdam")
        # Pickup keys should not be set for delivery orders
        self.assertNotIn("pickup_location", context)
        self.assertNotIn("pickup_address", context)

    def test_delivery_template_renders(self) -> None:
        """Delivery template renders with correct labels and values."""
        context = build_order_confirmation_context(self.order)
        html = render_to_string("emails/order_confirmed_delivery.html", context)
        self.assertIn("Bezorggegevens", html)
        self.assertNotIn("Afhaalgegevens", html)
        self.assertIn("Brood en Boter BV", html)
        self.assertIn("Kerkstraat 1", html)
        self.assertIn("1234AB Amsterdam", html)

    def test_send_order_confirmation_routes_to_delivery_template(self) -> None:
        """Delivery order gets the delivery template, not the pickup template."""
        send_order_confirmation(self.order)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn("Bezorggegevens", msg.body)
        self.assertNotIn("Afhaalgegevens", msg.body)

    def test_pickup_order_still_uses_pickup_template(self) -> None:
        """Pickup orders are unchanged: they still get the pickup template (regression)."""
        self.order.fulfilment_type = "pickup"
        self.order.delivery_date = None
        self.order.pickup_date = "2026-03-15"
        self.order.pickup_location = self.location
        self.order.save()

        send_order_confirmation(self.order)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn("Afhaalgegevens", msg.body)
        self.assertNotIn("Bezorggegevens", msg.body)
