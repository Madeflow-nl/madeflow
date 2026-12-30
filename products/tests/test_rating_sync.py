"""Tests for ProductRating -> Product score sync (management command)."""

from __future__ import annotations

from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from products.models import Product, ProductRating


class ProductRatingSyncTests(MadeFlowTestCase):
    """Batch sync of ProductRating -> Product.rating_score/rating_count via management command."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
        )

    def _create_order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("5.00"),
            fulfilment_type="pickup",
        )

    def test_ratings_not_synced_on_save(self) -> None:
        """Creating a rating does NOT auto-update the product (no signal)."""
        order = self._create_order()
        ProductRating.objects.create(
            product=self.product, order=order, customer=self.customer, stars=4
        )
        self.product.refresh_from_db()
        self.assertIsNone(self.product.rating_score)
        self.assertEqual(self.product.rating_count, 0)

    def test_duplicate_product_order_raises_integrity_error(self) -> None:
        """Same product+order combination raises IntegrityError."""
        order = self._create_order()
        ProductRating.objects.create(
            product=self.product, order=order, customer=self.customer, stars=4
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductRating.objects.create(
                product=self.product, order=order, customer=self.customer, stars=2
            )

    def test_recalculate_ratings_command(self) -> None:
        """Management command recalculates scores from existing ProductRatings."""
        order = self._create_order()
        ProductRating.objects.create(
            product=self.product, order=order, customer=self.customer, stars=3
        )
        # Score is not set (no signal)
        self.product.refresh_from_db()
        self.assertIsNone(self.product.rating_score)

        out = StringIO()
        call_command("recalculate_ratings", stdout=out)

        self.product.refresh_from_db()
        self.assertEqual(self.product.rating_score, Decimal("3.0"))
        self.assertEqual(self.product.rating_count, 1)
        self.assertIn("Recalculated", out.getvalue())

    def test_recalculate_averages_multiple_ratings(self) -> None:
        """Management command correctly averages multiple ratings."""
        order1 = self._create_order()
        order2 = self._create_order()
        ProductRating.objects.create(
            product=self.product, order=order1, customer=self.customer, stars=4
        )
        ProductRating.objects.create(
            product=self.product, order=order2, customer=self.customer, stars=2
        )

        call_command("recalculate_ratings", stdout=StringIO())

        self.product.refresh_from_db()
        self.assertEqual(self.product.rating_score, Decimal("3.0"))
        self.assertEqual(self.product.rating_count, 2)

    def test_recalculate_clears_score_when_no_ratings(self) -> None:
        """Management command clears score when all ratings are deleted."""
        order = self._create_order()
        rating = ProductRating.objects.create(
            product=self.product, order=order, customer=self.customer, stars=5
        )
        # Manually set a score to simulate previous state
        Product.objects.filter(pk=self.product.pk).update(
            rating_score=Decimal("5.0"), rating_count=1
        )
        rating.delete()

        call_command("recalculate_ratings", stdout=StringIO())

        self.product.refresh_from_db()
        self.assertIsNone(self.product.rating_score)
        self.assertEqual(self.product.rating_count, 0)
