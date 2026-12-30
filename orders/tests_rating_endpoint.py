"""Tests for product rating endpoint."""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product, ProductRating


@override_settings(ALLOWED_HOSTS=["*"])
class RatingEndpointTestCase(TestCase):
    """Base test case for rating endpoint tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.name = "Test Bakkerij"
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.domain_verified = True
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
        self.base_url = f"/api/orders/{self.plain_token}/rate/"


class ValidRatingTests(RatingEndpointTestCase):
    """Tests for valid rating requests."""

    def test_valid_rating_saved_and_renders_thank_you(self) -> None:
        """Valid request saves rating and renders thank-you page."""
        url = f"{self.base_url}?product={self.product.pk}&stars=4"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "webshop/review_thank_you.html")
        self.assertTrue(
            ProductRating.objects.filter(product=self.product, order=self.order, stars=4).exists()
        )

    def test_rating_stores_customer(self) -> None:
        """Rating stores the correct customer."""
        url = f"{self.base_url}?product={self.product.pk}&stars=5"
        self.client.get(url)
        rating = ProductRating.objects.get(product=self.product, order=self.order)
        self.assertEqual(rating.customer, self.customer)


class InvalidRatingTests(RatingEndpointTestCase):
    """Tests for invalid rating requests."""

    def test_invalid_token_returns_404(self) -> None:
        """Invalid tracking token returns 404."""
        url = "/api/orders/invalid_token/rate/?product=1&stars=3"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_product_not_in_order_returns_400(self) -> None:
        """Product not in order returns 400."""
        other_product = Product.objects.create(
            tenant=self.tenant,
            name="Broodje",
            sku="BRO-001",
            is_active=True,
        )
        url = f"{self.base_url}?product={other_product.pk}&stars=3"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 400)

    def test_stars_below_1_returns_400(self) -> None:
        """Stars below 1 returns 400."""
        url = f"{self.base_url}?product={self.product.pk}&stars=0"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 400)

    def test_stars_above_5_returns_400(self) -> None:
        """Stars above 5 returns 400."""
        url = f"{self.base_url}?product={self.product.pk}&stars=6"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 400)

    def test_missing_params_returns_400(self) -> None:
        """Missing product or stars returns 400."""
        response = self.client.get(self.base_url)
        self.assertEqual(response.status_code, 400)

    def test_duplicate_rating_renders_thank_you(self) -> None:
        """Duplicate rating renders thank-you page (idempotent)."""
        ProductRating.objects.create(
            product=self.product,
            order=self.order,
            customer=self.customer,
            stars=4,
        )
        url = f"{self.base_url}?product={self.product.pk}&stars=5"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "webshop/review_thank_you.html")
