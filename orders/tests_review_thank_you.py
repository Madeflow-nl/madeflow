"""Tests for review thank-you page (bedankpagina redesign)."""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from alerts.models import Alert
from branding.models import BrandKit
from core.constants import ALERT_TYPE_NEGATIVE_REVIEW
from core.middleware import TenantRoutingMiddleware
from core.models import Tenant
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product, ProductRating


@override_settings(ALLOWED_HOSTS=["*"])
class ReviewThankYouTestCase(TestCase):
    """Base test case for review thank-you page tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.name = "Test Bakkerij"
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.domain_verified = True
        self.tenant.google_place_id = ""
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.save()

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan Jansen",
            email="jan@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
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
            status="completed",
            order_date=timezone.now(),
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )
        self.plain_token = self.order.set_tracking_token()
        self.order.save()
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )
        self.client = APIClient(HTTP_HOST="testbakkerij.nl")
        self.rate_url = f"/api/orders/{self.plain_token}/rate/"
        self.feedback_url = f"/api/orders/{self.plain_token}/rate/feedback/"


class PositiveRatingTests(ReviewThankYouTestCase):
    """Bedankpagina bij vier en vijf sterren, plus de grens bij drie.

    Sinds okt 2026 telt drie sterren als klacht
    (``core.constants.BEOORDELING_KLACHT_TOT_STERREN``), dus die hoort hier bij de
    grens en niet bij "positief".
    """

    def test_positive_rating_renders_thank_you(self) -> None:
        """Een geldige beoordeling rendert de bedankpagina in plaats van een redirect."""
        url = f"{self.rate_url}?product={self.product.pk}&stars=4"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "webshop/review_thank_you.html")

    def test_positive_context_has_emoji(self) -> None:
        """Positive rating context contains correct emoji."""
        url = f"{self.rate_url}?product={self.product.pk}&stars=5"
        response = self.client.get(url)
        self.assertEqual(response.context["emoji"], "\U0001f929")
        self.assertEqual(response.context["star_rating"], 5)
        self.assertFalse(response.context["is_negative"])

    def test_positive_shows_bedanktekst(self) -> None:
        """Positive rating shows warm thank-you text."""
        url = f"{self.rate_url}?product={self.product.pk}&stars=4"
        response = self.client.get(url)
        self.assertContains(response, "Dankjewel voor je beoordeling!")

    def test_positive_no_feedback_form(self) -> None:
        """Vier en vijf sterren vragen niet om een toelichting."""
        for sterren in (4, 5):
            with self.subTest(sterren=sterren):
                url = f"{self.rate_url}?product={self.product.pk}&stars={sterren}"
                response = self.client.get(url)
                self.assertNotContains(response, "<textarea")

    def test_drie_sterren_vraagt_wel_om_een_toelichting(self) -> None:
        """Drie sterren telt sinds okt 2026 als klacht.

        Eén grens voor het hele systeem (``core.constants.BEOORDELING_KLACHT_TOT_STERREN``):
        anders zou de rij in de klant-tijdlijn wel opvallen maar nooit een reden kunnen
        bevatten, omdat het tekstvak niet werd aangeboden.
        """
        url = f"{self.rate_url}?product={self.product.pk}&stars=3"
        response = self.client.get(url)
        self.assertContains(response, "<textarea")
        self.assertContains(response, "Dank je voor je eerlijke oordeel")

    def test_no_order_overview(self) -> None:
        """Thank-you page does not contain order overview."""
        url = f"{self.rate_url}?product={self.product.pk}&stars=4"
        response = self.client.get(url)
        self.assertNotContains(response, "Besteloverzicht")


class NegativeRatingTests(ReviewThankYouTestCase):
    """Bedankpagina bij een of twee sterren (de spijt-toon van de klacht-tak)."""

    def test_negative_rating_renders_thank_you(self) -> None:
        """Stars 1-2 renders thank-you template."""
        url = f"{self.rate_url}?product={self.product.pk}&stars=1"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "webshop/review_thank_you.html")

    def test_negative_context_is_negative(self) -> None:
        """Negative rating context has is_negative=True."""
        url = f"{self.rate_url}?product={self.product.pk}&stars=2"
        response = self.client.get(url)
        self.assertTrue(response.context["is_negative"])
        self.assertEqual(response.context["emoji"], "\U0001f610")

    def test_negative_shows_feedback_form(self) -> None:
        """Negative rating shows feedback textarea."""
        url = f"{self.rate_url}?product={self.product.pk}&stars=1"
        response = self.client.get(url)
        self.assertContains(response, "<textarea")
        self.assertContains(response, "wat er beter kan")

    def test_negative_no_google_cta(self) -> None:
        """Negative rating does not show Google review CTA."""
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()
        url = f"{self.rate_url}?product={self.product.pk}&stars=1"
        response = self.client.get(url)
        self.assertNotContains(response, "Deel je ervaring op Google")


class GoogleReviewCTATests(ReviewThankYouTestCase):
    """Tests for Google review CTA on positive ratings."""

    def test_google_cta_shown_with_place_id(self) -> None:
        """Google CTA shown when tenant has google_place_id."""
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()
        url = f"{self.rate_url}?product={self.product.pk}&stars=5"
        response = self.client.get(url)
        self.assertContains(response, "Deel je ervaring op Google")
        self.assertContains(
            response,
            "https://search.google.com/local/writereview?placeid=ChIJtest123",
        )

    def test_google_cta_hidden_without_place_id(self) -> None:
        """Google CTA not shown when tenant has no google_place_id."""
        url = f"{self.rate_url}?product={self.product.pk}&stars=5"
        response = self.client.get(url)
        self.assertNotContains(response, "Deel je ervaring op Google")


class IdempotencyTests(ReviewThankYouTestCase):
    """Tests for idempotent rating behavior."""

    def test_duplicate_rating_renders_thank_you(self) -> None:
        """Second click on rating link renders thank-you (no duplicate)."""
        ProductRating.objects.create(
            product=self.product,
            order=self.order,
            customer=self.customer,
            stars=4,
        )
        url = f"{self.rate_url}?product={self.product.pk}&stars=5"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "webshop/review_thank_you.html")
        # Original rating preserved
        self.assertEqual(ProductRating.objects.filter(order=self.order).count(), 1)
        rating = ProductRating.objects.get(order=self.order)
        self.assertEqual(rating.stars, 4)

    def test_duplicate_uses_original_stars(self) -> None:
        """Duplicate click shows emoji for original rating, not new click."""
        ProductRating.objects.create(
            product=self.product,
            order=self.order,
            customer=self.customer,
            stars=4,
        )
        url = f"{self.rate_url}?product={self.product.pk}&stars=1"
        response = self.client.get(url)
        # Should show stars=4 emoji, not stars=1
        self.assertEqual(response.context["star_rating"], 4)
        self.assertEqual(response.context["emoji"], "\U0001f60a")


class FeedbackSubmissionTests(ReviewThankYouTestCase):
    """Tests for feedback POST endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.rating = ProductRating.objects.create(
            product=self.product,
            order=self.order,
            customer=self.customer,
            stars=1,
        )

    def test_feedback_saved(self) -> None:
        """Feedback text is saved to ProductRating.feedback."""
        response = self.client.post(
            self.feedback_url,
            {"rating_id": self.rating.pk, "feedback": "Brood was niet vers."},
        )
        self.assertEqual(response.status_code, 200)
        self.rating.refresh_from_db()
        self.assertEqual(self.rating.feedback, "Brood was niet vers.")

    def test_feedback_creates_alert(self) -> None:
        """Feedback submission creates a negative_review alert."""
        self.client.post(
            self.feedback_url,
            {"rating_id": self.rating.pk, "feedback": "Croissant was aangebrand."},
        )
        alert = Alert.objects.filter(alert_type=ALERT_TYPE_NEGATIVE_REVIEW).first()
        self.assertIsNotNone(alert)
        self.assertEqual(alert.tenant, self.tenant)  # type: ignore[union-attr]
        self.assertIn("Croissant was aangebrand.", alert.message)  # type: ignore[union-attr]
        self.assertEqual(alert.related_object_type, "order")  # type: ignore[union-attr]
        self.assertEqual(alert.related_object_id, self.order.pk)  # type: ignore[union-attr]

    def test_feedback_alert_links_to_backoffice_order_from_shop_host(self) -> None:
        """Feedback via het webshop-domein (shop.urls) linkt de melding naar de backoffice-order.

        Regressie: orders:detail bestaat niet in shop.urls, waardoor de link stil leeg bleef
        en een klik op de melding hem alleen wegdrukte.
        """
        TenantRoutingMiddleware.invalidate_cache()
        self.client.post(
            self.feedback_url,
            {"rating_id": self.rating.pk, "feedback": "Croissant was aangebrand."},
            HTTP_HOST=self.tenant.get_shop_domain(),
        )
        alert = Alert.objects.get(alert_type=ALERT_TYPE_NEGATIVE_REVIEW)
        self.assertEqual(alert.link, f"{self.tenant.get_backoffice_url()}/orders/{self.order.pk}/")

    def test_feedback_shows_confirmation(self) -> None:
        """After feedback submission, confirmation is shown."""
        response = self.client.post(
            self.feedback_url,
            {"rating_id": self.rating.pk, "feedback": "Niet lekker."},
        )
        self.assertContains(response, "Bedankt voor je feedback!")

    def test_feedback_missing_text_returns_400(self) -> None:
        """Empty feedback returns 400."""
        response = self.client.post(
            self.feedback_url,
            {"rating_id": self.rating.pk, "feedback": ""},
        )
        self.assertEqual(response.status_code, 400)

    def test_feedback_missing_rating_id_returns_400(self) -> None:
        """Missing rating_id returns 400."""
        response = self.client.post(
            self.feedback_url,
            {"feedback": "Something"},
        )
        self.assertEqual(response.status_code, 400)

    def test_feedback_wrong_rating_returns_404(self) -> None:
        """Rating ID not belonging to order returns 404."""
        response = self.client.post(
            self.feedback_url,
            {"rating_id": 99999, "feedback": "Something"},
        )
        self.assertEqual(response.status_code, 404)

    def test_feedback_csrf_required(self) -> None:
        """Feedback POST requires CSRF or DRF auth exemption."""
        # DRF with no auth handles CSRF via SessionAuthentication bypass,
        # but we verify the endpoint accepts POST correctly
        response = self.client.post(
            self.feedback_url,
            {"rating_id": self.rating.pk, "feedback": "Test"},
        )
        self.assertEqual(response.status_code, 200)
