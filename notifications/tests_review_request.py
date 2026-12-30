"""Tests for review request email templates and customer detection."""

from __future__ import annotations

from decimal import Decimal

from django.core import mail
from django.template.loader import render_to_string
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from notifications.context import build_review_google_context, build_review_rating_context
from notifications.services import is_new_customer
from notifications.services.preferences import send_review_google, send_review_rating
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class ReviewRequestTestCase(TestCase):
    """Base test case with common setup."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(slug="default")
        self.tenant.name = "Test Bakkerij"
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.google_place_id = "ChIJ_test_place_id"
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.color_accent = "#c9a961"
        self.brandkit.save()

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
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="completed",
            order_date=timezone.now(),
            total=Decimal("7.50"),
            fulfilment_type="pickup",
            tracking_token="a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )


# ---------------------------------------------------------------------------
# is_new_customer tests
# ---------------------------------------------------------------------------


class IsNewCustomerTests(ReviewRequestTestCase):
    """Tests for is_new_customer detection."""

    def test_new_customer_no_previous_orders(self) -> None:
        """First order: customer is new."""
        self.assertTrue(is_new_customer(self.order))

    def test_returning_customer_with_completed_order(self) -> None:
        """Second order after a completed one: customer is returning."""
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-10",
            status="completed",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            fulfilment_type="pickup",
        )
        self.assertFalse(is_new_customer(self.order))

    def test_cancelled_orders_dont_count(self) -> None:
        """Cancelled previous orders don't make customer returning."""
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-10",
            status="cancelled",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            fulfilment_type="pickup",
        )
        self.assertTrue(is_new_customer(self.order))


# ---------------------------------------------------------------------------
# Template A: Google review
# ---------------------------------------------------------------------------


class GoogleReviewTemplateTests(ReviewRequestTestCase):
    """Tests for Google review request template."""

    def _render(self) -> str:
        context = build_review_google_context(self.order)
        return render_to_string("emails/review_request_google.html", context)

    def test_renders_without_errors(self) -> None:
        """Template renders without errors."""
        html = self._render()
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 0)

    def test_cta_links_to_google_reviews(self) -> None:
        """CTA links to Google Reviews URL."""
        html = self._render()
        self.assertIn("Review achterlaten op Google", html)
        self.assertIn("ChIJ_test_place_id", html)

    def test_google_knop_zonder_klikvolgen(self) -> None:
        """De Google-knop krijgt data-pm-no-track: adblockers blokkeren de Postmark-tussenlink."""
        html = self._render()
        self.assertRegex(
            html, r'<a href="https://search\.google\.com/local/writereview[^>]*data-pm-no-track'
        )

    def test_vraagt_te_noemen_wat_je_kocht(self) -> None:
        """Mail vraagt de klant in de review te noemen wat die kocht of bakte."""
        html = self._render()
        self.assertIn("Vertel je erbij wat je kocht of bakte?", html)

    def test_not_sent_without_google_place_id(self) -> None:
        """Google review URL is empty when google_place_id is empty."""
        self.tenant.google_place_id = ""
        self.tenant.save()
        context = build_review_google_context(self.order)
        self.assertEqual(context["google_review_url"], "")

    def test_product_names_visible(self) -> None:
        """Product names are shown as reminder."""
        html = self._render()
        self.assertIn("Croissant", html)

    def test_no_prices_in_email(self) -> None:
        """Google review email does not contain prices."""
        html = self._render()
        self.assertNotIn("7.50", html)
        self.assertNotIn("2.50", html)

    def test_sends_email_to_customer(self) -> None:
        """send_review_google sends email to customer."""
        result = send_review_google(self.order)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])


# ---------------------------------------------------------------------------
# Template B: Star rating
# ---------------------------------------------------------------------------


class StarRatingTemplateTests(ReviewRequestTestCase):
    """Tests for product star rating template."""

    def _render(self) -> str:
        context = build_review_rating_context(self.order)
        return render_to_string("emails/review_request_rating.html", context)

    def test_renders_without_errors(self) -> None:
        """Template renders without errors."""
        html = self._render()
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 0)

    def test_five_star_links_in_email(self) -> None:
        """Email contains 5 star links."""
        html = self._render()
        for n in range(1, 6):
            self.assertIn(f"stars={n}", html)

    def test_star_links_contain_correct_params(self) -> None:
        """Each star link has correct product and stars params."""
        context = build_review_rating_context(self.order)
        product_entry = context["rating_product"]
        for n in range(1, 6):
            url = product_entry["star_urls"][n]
            self.assertIn(f"product={self.product.pk}", url)
            self.assertIn(f"stars={n}", url)

    def test_product_name_in_subject(self) -> None:
        """Subject contains product name."""
        context = build_review_rating_context(self.order)
        self.assertIn("Croissant", context["subject"])

    def test_sends_email_to_customer(self) -> None:
        """send_review_rating sends email to customer."""
        result = send_review_rating(self.order)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])
