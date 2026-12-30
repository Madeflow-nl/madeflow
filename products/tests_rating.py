"""Tests for the ProductRating model."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import Product, ProductRating, VatCategory


class ProductRatingTestBase(TestCase):
    """Base test class with common setup."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.customer = Customer.objects.create(
            name="Test Klant",
            email="test@example.com",
            tenant=self.tenant,
        )
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.vat_category, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.21")},
        )
        self.product = Product.objects.create(
            name="Croissant",
            sku="CRO001",
            is_active=True,
            vat_category=self.vat_category,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_location=self.location,
        )


class ProductRatingCreateTests(ProductRatingTestBase):
    """Tests for creating ProductRating instances."""

    def test_create_rating_valid_stars(self) -> None:
        """ProductRating can be created with stars 1-5."""
        for stars in range(1, 6):
            rating = ProductRating.objects.create(
                product=self.product,
                order=Order.objects.create(
                    tenant=self.tenant,
                    customer=self.customer,
                    status="completed",
                    payment_method="mollie",
                    order_date=timezone.now(),
                    total=Decimal("10.00"),
                ),
                customer=self.customer,
                stars=stars,
            )
            self.assertEqual(rating.stars, stars)

    def test_stars_below_1_fails(self) -> None:
        """Stars value below 1 fails validation."""
        rating = ProductRating(
            product=self.product,
            order=self.order,
            customer=self.customer,
            stars=0,
        )
        with self.assertRaises(ValidationError):
            rating.full_clean()

    def test_stars_above_5_fails(self) -> None:
        """Stars value above 5 fails validation."""
        rating = ProductRating(
            product=self.product,
            order=self.order,
            customer=self.customer,
            stars=6,
        )
        with self.assertRaises(ValidationError):
            rating.full_clean()

    def test_unique_together_product_order(self) -> None:
        """Duplicate rating for same product+order fails."""
        ProductRating.objects.create(
            product=self.product,
            order=self.order,
            customer=self.customer,
            stars=4,
        )
        with self.assertRaises(IntegrityError):
            ProductRating.objects.create(
                product=self.product,
                order=self.order,
                customer=self.customer,
                stars=5,
            )


class ProductRatingCascadeTests(ProductRatingTestBase):
    """Tests for cascade delete behavior."""

    def test_cascade_delete_product(self) -> None:
        """Deleting a product removes its ratings."""
        ProductRating.objects.create(
            product=self.product,
            order=self.order,
            customer=self.customer,
            stars=4,
        )
        self.assertEqual(ProductRating.objects.count(), 1)
        self.product.delete()
        self.assertEqual(ProductRating.objects.count(), 0)

    def test_cascade_delete_order(self) -> None:
        """Deleting an order removes its ratings."""
        ProductRating.objects.create(
            product=self.product,
            order=self.order,
            customer=self.customer,
            stars=4,
        )
        self.assertEqual(ProductRating.objects.count(), 1)
        self.order.delete()
        self.assertEqual(ProductRating.objects.count(), 0)

    def test_str_representation(self) -> None:
        """__str__ returns expected format."""
        rating = ProductRating.objects.create(
            product=self.product,
            order=self.order,
            customer=self.customer,
            stars=4,
        )
        self.assertIn("Croissant", str(rating))
        self.assertIn("4\u2605", str(rating))
