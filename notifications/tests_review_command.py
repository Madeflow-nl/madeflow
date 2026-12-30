"""Tests for send_review_requests management command."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class ReviewCommandTestCase(TestCase):
    """Base test case with common setup."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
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
        self.now = timezone.now()
        self.three_days_ago = (self.now - timedelta(days=3)).date()

    def _create_order(self, **kwargs: object) -> Order:
        """Create an order for testing."""
        defaults: dict[str, object] = {
            "customer": self.customer,
            "pickup_location": self.location,
            "pickup_date": self.three_days_ago,
            "status": "completed",
            "order_date": self.now,
            "total": Decimal("7.50"),
            "fulfilment_type": "pickup",
            "tracking_token": "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d",
        }
        defaults["tenant"] = self.tenant
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )
        return order


class CommandSelectionTests(ReviewCommandTestCase):
    """Tests for command order selection."""

    def test_selects_orders_2_days_after_pickup(self) -> None:
        """Command selects orders 2+ days after pickup_date."""
        order = self._create_order()
        out = StringIO()
        call_command("send_review_requests", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        order.refresh_from_db()
        self.assertIsNotNone(order.review_request_sent_at)

    def test_skips_orders_less_than_2_days(self) -> None:
        """Command skips orders < 2 days after pickup_date."""
        yesterday = (self.now - timedelta(days=1)).date()
        self._create_order(pickup_date=yesterday)
        out = StringIO()
        call_command("send_review_requests", stdout=out)
        self.assertEqual(len(mail.outbox), 0)

    def test_skips_orders_with_review_already_sent(self) -> None:
        """Command skips orders with review_request_sent_at filled."""
        self._create_order(review_request_sent_at=self.now)
        out = StringIO()
        call_command("send_review_requests", stdout=out)
        self.assertEqual(len(mail.outbox), 0)

    def test_skips_cancelled_orders(self) -> None:
        """Command skips cancelled orders."""
        self._create_order(status="cancelled")
        out = StringIO()
        call_command("send_review_requests", stdout=out)
        self.assertEqual(len(mail.outbox), 0)

    def test_skips_refunded_orders(self) -> None:
        """Command skips refunded orders."""
        self._create_order(status="refunded")
        out = StringIO()
        call_command("send_review_requests", stdout=out)
        self.assertEqual(len(mail.outbox), 0)


class DryRunTests(ReviewCommandTestCase):
    """Tests for --dry-run flag."""

    def test_dry_run_does_not_send_emails(self) -> None:
        """--dry-run does not send any emails."""
        order = self._create_order()
        out = StringIO()
        call_command("send_review_requests", "--dry-run", stdout=out)
        self.assertEqual(len(mail.outbox), 0)
        output = out.getvalue()
        self.assertIn("[DRY RUN]", output)
        order.refresh_from_db()
        self.assertIsNone(order.review_request_sent_at)

    def test_sends_and_sets_timestamp(self) -> None:
        """Without --dry-run, sends email and sets review_request_sent_at."""
        order = self._create_order()
        out = StringIO()
        call_command("send_review_requests", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        order.refresh_from_db()
        self.assertIsNotNone(order.review_request_sent_at)


class VariantSelectionTests(ReviewCommandTestCase):
    """Tests for correct variant selection (Google vs rating)."""

    def test_new_customer_gets_google_variant(self) -> None:
        """New customer with google_place_id gets Google review email."""
        self._create_order()
        out = StringIO()
        call_command("send_review_requests", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Was het een cadeautje?", mail.outbox[0].subject)

    def test_new_customer_skipped_without_google_place_id(self) -> None:
        """New customer without google_place_id is skipped."""
        self.tenant.google_place_id = ""
        self.tenant.save()
        self._create_order()
        out = StringIO()
        call_command("send_review_requests", stdout=out)
        self.assertEqual(len(mail.outbox), 0)

    def test_returning_customer_gets_rating_variant(self) -> None:
        """Returning customer gets star rating email."""
        # Create previous completed order
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="completed",
            order_date=self.now,
            total=Decimal("5.00"),
            fulfilment_type="pickup",
        )
        self._create_order()
        out = StringIO()
        call_command("send_review_requests", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Werd je", mail.outbox[0].subject)


class PostOrderTests(ReviewCommandTestCase):
    """Per post: twee dagen na de verzenddag; eigen bezorging (b2b) nooit (3 nov 2026)."""

    def _bezorgorder(self, *, shipping_method: str, dagen_geleden: int) -> Order:
        return self._create_order(
            fulfilment_type="delivery",
            pickup_location=None,
            pickup_date=None,
            delivery_date=(self.now - timedelta(days=dagen_geleden)).date(),
            shipping_method=shipping_method,
        )

    def test_postorder_krijgt_reviewmail_na_twee_dagen(self) -> None:
        order = self._bezorgorder(shipping_method="pakket", dagen_geleden=3)
        call_command("send_review_requests", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        order.refresh_from_db()
        self.assertIsNotNone(order.review_request_sent_at)

    def test_postorder_nog_niet_binnen_twee_dagen(self) -> None:
        self._bezorgorder(shipping_method="brievenbuspakje", dagen_geleden=1)
        call_command("send_review_requests", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 0)

    def test_eigen_bezorging_krijgt_geen_reviewmail(self) -> None:
        order = self._bezorgorder(shipping_method="", dagen_geleden=3)
        call_command("send_review_requests", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 0)
        order.refresh_from_db()
        self.assertIsNone(order.review_request_sent_at)
