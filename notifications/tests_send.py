"""Tests for email send functions and helpers."""

from __future__ import annotations

from decimal import Decimal

from django.core import mail
from django.core.files.base import ContentFile
from django.core.mail import EmailMultiAlternatives
from django.test import TestCase, override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.constants import MADEFLOW_LOGO_URL
from core.models import Tenant
from core.tests_upload_fixtures import PNG_BYTES
from customers.models import Customer
from notifications.context import (
    build_new_order_bakery_context,
    build_order_confirmation_context,
)
from notifications.services import (
    _get_from_email,
    _should_send_baker_email,
    html_to_plain_text,
    send_email,
)
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class SendEmailMultipartTests(TestCase):
    """Tests for send_email multipart behavior."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(slug="default")
        self.tenant.name = "Test Bakkerij"
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)

        self.customer = Customer.objects.create(
            name="Jan Jansen",
            email="jan@example.com",
            tenant=self.tenant,
        )
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.product = Product.objects.create(
            name="Croissant",
            sku="CROI-001",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("7.50"),
            fulfilment_type="pickup",
            tenant=self.tenant,
        )

    def test_send_email_multipart(self) -> None:
        """send_email sends multipart email (HTML + plain text)."""
        context = build_order_confirmation_context(self.order)
        result = send_email(
            template_name="emails/order_confirmed_pickup.html",
            context=context,
            recipient_email="test@example.com",
        )
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        # Plain text body
        self.assertIsInstance(msg.body, str)
        self.assertGreater(len(msg.body), 0)
        # HTML alternative
        assert isinstance(msg, EmailMultiAlternatives)
        self.assertEqual(len(msg.alternatives), 1)
        html_content, content_type = msg.alternatives[0]
        self.assertEqual(content_type, "text/html")
        self.assertIn("<", str(html_content))

    def test_transactional_mail_embeds_logo_without_touching_product_image(self) -> None:
        """Transactionele mail heeft geen openpixel en draagt alleen het logo inline."""
        self.product.image = "products/images/croissant.webp"
        self.product.save(update_fields=["image"])
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("7.50"),
            total_price=Decimal("7.50"),
        )
        context = build_new_order_bakery_context(self.order)

        send_email(
            template_name="emails/baker_new_order.html",
            context=context,
            recipient_email="test@example.com",
            tenant=self.tenant,
            email_type="bakery_new_order",
        )

        msg = mail.outbox[0]
        assert isinstance(msg, EmailMultiAlternatives)
        self.assertFalse(msg.track_opens)  # type: ignore[attr-defined]
        self.assertFalse(msg.track_clicks)  # type: ignore[attr-defined]
        html_content, _ = msg.alternatives[0]
        html = str(html_content)
        self.assertEqual(msg.mixed_subtype, "related")
        self.assertEqual(len(msg.attachments), 1)
        inline_logo = msg.attachments[0]
        content_id = str(inline_logo["Content-ID"])
        self.assertRegex(content_id, r"^<.+\.email-logo@inline>$")
        self.assertIn(f'src="cid:{content_id[1:-1]}"', html)
        self.assertNotIn(MADEFLOW_LOGO_URL, html)
        self.assertIn("/media/products/images/croissant.webp", html)
        self.assertEqual(inline_logo.get_content_disposition(), "inline")

    def test_customer_confirmation_embeds_tenant_logo(self) -> None:
        """Ook het bakkerijlogo in de klantbevestiging reist in de mail mee."""
        self.brandkit.logo.save("test-logo.png", ContentFile(PNG_BYTES), save=True)
        context = build_order_confirmation_context(self.order)
        external_logo_url = str(context["logo_url"])

        send_email(
            template_name="emails/order_confirmed_pickup.html",
            context=context,
            recipient_email="test@example.com",
            tenant=self.tenant,
            email_type="order_confirmation",
        )

        msg = mail.outbox[0]
        assert isinstance(msg, EmailMultiAlternatives)
        html_content, _ = msg.alternatives[0]
        html = str(html_content)
        content_id = str(msg.attachments[0]["Content-ID"])
        self.assertIn(f'src="cid:{content_id[1:-1]}"', html)
        self.assertNotIn(external_logo_url, html)

    def test_afmeldbare_mail_houdt_openpixel_en_provider_linkdefault(self) -> None:
        """Reviewmail zet de openpixel zelf aan; linktracking volgt de provider."""
        send_email(
            template_name="emails/order_confirmed_pickup.html",
            context=build_order_confirmation_context(self.order),
            recipient_email="test@example.com",
            tenant=self.tenant,
            email_type="review_rating",
        )

        self.assertIs(getattr(mail.outbox[0], "track_opens", None), True)
        self.assertFalse(hasattr(mail.outbox[0], "track_clicks"))

    def test_send_email_with_reply_to(self) -> None:
        """send_email passes reply_to header."""
        context = build_order_confirmation_context(self.order)
        send_email(
            template_name="emails/order_confirmed_pickup.html",
            context=context,
            recipient_email="test@example.com",
            reply_to="reply@bakkerij.nl",
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].reply_to, ["reply@bakkerij.nl"])


class GetFromEmailTests(TestCase):
    """Tests for _get_from_email."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(slug="default")

    def test_returns_tenant_domain_when_set(self) -> None:
        """Returns bestelling@domain when tenant.domain is filled."""
        self.tenant.domain = "koekenhuis.example"
        self.tenant.save()
        result = _get_from_email(self.tenant)
        self.assertEqual(result, "bestelling@koekenhuis.example")

    def test_uses_domain_not_mailgun_domain(self) -> None:
        """Uses tenant.domain, not tenant.mailgun_domain, for from-address."""
        self.tenant.domain = "koekenhuis.example"
        self.tenant.mailgun_domain = "mg.koekenhuis.example"
        self.tenant.save()
        result = _get_from_email(self.tenant)
        self.assertEqual(result, "bestelling@koekenhuis.example")

    @override_settings(DEFAULT_FROM_EMAIL="fallback@example.com")
    def test_returns_default_when_no_domain(self) -> None:
        """Returns DEFAULT_FROM_EMAIL when domain is empty."""
        self.tenant.domain = ""
        self.tenant.save()
        result = _get_from_email(self.tenant)
        self.assertEqual(result, "fallback@example.com")


class ShouldSendBakerEmailTests(TestCase):
    """Tests for _should_send_baker_email."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(slug="default")

    def test_inbox_returns_false(self) -> None:
        """notification_preference='inbox' returns False."""
        self.tenant.notification_preference = "inbox"
        self.assertFalse(_should_send_baker_email(self.tenant))

    def test_email_returns_true(self) -> None:
        """notification_preference='email' returns True."""
        self.tenant.notification_preference = "email"
        self.assertTrue(_should_send_baker_email(self.tenant))

    def test_both_returns_true(self) -> None:
        """notification_preference='both' returns True."""
        self.tenant.notification_preference = "both"
        self.assertTrue(_should_send_baker_email(self.tenant))


class HtmlToPlainTextTests(TestCase):
    """Tests for html_to_plain_text."""

    def test_strips_tags(self) -> None:
        """HTML tags are stripped."""
        result = html_to_plain_text("<p>Hello <strong>world</strong></p>")
        self.assertNotIn("<", result)
        self.assertIn("Hello", result)
        self.assertIn("world", result)

    def test_preserves_line_structure(self) -> None:
        """Block elements produce newlines."""
        html = "<p>Paragraph 1</p><p>Paragraph 2</p>"
        result = html_to_plain_text(html)
        self.assertIn("\n", result)

    def test_handles_br_tags(self) -> None:
        """<br> tags produce newlines."""
        result = html_to_plain_text("Line 1<br>Line 2")
        self.assertIn("\n", result)

    def test_knop_houdt_zijn_adres_in_de_tekstversie(self) -> None:
        html = (
            '<p>Hoi</p><a href="https://shop.test/x/" data-plain-link style="color: red">'
            'Bevestig</a> en <a href="https://shop.test/y/">voetlink</a>'
        )
        result = html_to_plain_text(html)
        self.assertIn("Bevestig: https://shop.test/x/", result)
        self.assertIn("voetlink (https://shop.test/y/)", result)

    def test_decodes_html_entities(self) -> None:
        """Common HTML entities are decoded."""
        result = html_to_plain_text("Price: &euro;10 &amp; tax")
        self.assertIn("\u20ac", result)
        self.assertIn("&", result)
