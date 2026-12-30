"""Auto-gesplitst uit api/tests.py (3.2.4a tests-package split, 2026-05-03).

Imports zijn breed overgenomen uit het origineel; ruff trimt ongebruikte
tijdens pre-commit.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from announcements.models import Announcement
from api.tests._base import OrderCreateEndpointTestBase
from core.models import Tenant
from customers.models import Customer
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from products.models import (
    PriceCategory,
    Product,
    ProductPrice,
    VatCategory,
)


class OrderCreateNotesValidationTest(TestCase):
    """Tests for notes max_length validation."""

    def setUp(self) -> None:
        self.client = APIClient()

    def test_create_order_notes_too_long(self) -> None:
        """POST with notes > 1000 chars returns 400."""
        long_notes = "x" * 1001

        response = self.client.post(
            "/api/orders/",
            {
                "customer_name": "Test User",
                "customer_email": "test@example.com",
                "lines": [{"product_id": 1, "quantity": 1}],
                "fulfilment_type": "pickup",
                "payment_method": "cod",
                "pickup_date": "2026-02-10",
                "pickup_location_id": 1,
                "notes": long_notes,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("notes", response.json())


class OrderCreationAvailabilityTest(TestCase):
    """Tests for availability validation in order creation."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.retail = PriceCategory.objects.get(slug="retail")
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test", email="test@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )
        self.product = Product.objects.create(
            name="WoZa Brood",
            sku="WZ-002",
            tenant=self.tenant,
            available_days=[3, 6],
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("5.00")
        )

    def test_order_with_unavailable_product_raises(self) -> None:
        """Order creation with unavailable product raises ValueError."""
        lines = [OrderLineInput(product_id=self.product.pk, quantity=1)]
        with self.assertRaises(ValueError, msg="Niet beschikbaar"):
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="pickup",
                payment_method="cod",
                tenant=self.tenant,
                pickup_date=date(2026, 4, 7),  # Tuesday
                pickup_location=self.location,
            )

    def test_order_with_available_product_succeeds(self) -> None:
        """Order creation with available product succeeds."""
        lines = [OrderLineInput(product_id=self.product.pk, quantity=1)]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            pickup_date=date(2026, 4, 1),  # Wednesday
            pickup_location=self.location,
        )
        self.assertIsNotNone(order.pk)

    def test_counter_skips_availability_check(self) -> None:
        """Counter orders skip availability validation."""
        lines = [OrderLineInput(product_id=self.product.pk, quantity=1)]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="not_paid",
            tenant=self.tenant,
        )
        self.assertIsNotNone(order.pk)


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class PickupDateValidationTests(OrderCreateEndpointTestBase):
    """Tests for server-side pickup date validation."""

    def _mock_localtime(self, year: int, month: int, day: int, hour: int) -> datetime:
        """Create a mock datetime for testing."""
        return datetime(year, month, day, hour, 0, tzinfo=timezone.get_current_timezone())

    def test_pickup_date_after_cutoff_rejected(self, mock_turnstile: MagicMock) -> None:
        """Pickup date that falls before cutoff_days + cutoff_time is rejected."""
        tenant = Tenant.load()
        tenant.order_cutoff_days = 2
        tenant.cutoff_time = time(18, 0)
        tenant.save()

        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            # Wednesday 19:00 → cutoff_days=2 + after cutoff → first available = Saturday
            mock_now.return_value = self._mock_localtime(2026, 2, 11, 19)

            data = self._pickup_order_data()
            data["pickup_date"] = "2026-02-13"  # Friday — too soon

            response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("afhaaldatum", response.json()["error"])

    def test_pickup_date_on_blocking_closure_rejected(self, mock_turnstile: MagicMock) -> None:
        """Pickup date tijdens een blokkerende sluiting wordt geweigerd (fail-closed)."""
        tenant = Tenant.load()
        Announcement.objects.create(
            tenant=tenant,
            title="Vakantie",
            body="We zijn met vakantie",
            start_date=date(2026, 7, 20),
            end_date=date(2026, 7, 31),
            blocks_orders=True,
        )

        with (
            patch("orders.services.available_dates.timezone.localtime") as mock_now,
            patch("announcements.services.timezone.localdate", return_value=date(2026, 7, 15)),
        ):
            mock_now.return_value = self._mock_localtime(2026, 7, 15, 10)

            data = self._pickup_order_data()
            data["pickup_date"] = "2026-07-25"  # Binnen de sluiting

            response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("afhaaldatum", response.json()["error"])

    def test_pickup_date_on_closed_day_rejected(self, mock_turnstile: MagicMock) -> None:
        """Pickup date on a closed day (open_days) is rejected."""
        # Set location open only on Saturday (6)
        self.location.open_days = [6]
        self.location.save()

        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            # Tuesday 10:00, cutoff_days=1 → first available = Wednesday
            # But location only open Saturday
            mock_now.return_value = self._mock_localtime(2026, 2, 10, 10)

            data = self._pickup_order_data()
            data["pickup_date"] = "2026-02-12"  # Thursday — location closed

            response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("afhaaldatum", response.json()["error"])

    def test_pickup_date_valid_accepted(self, mock_turnstile: MagicMock) -> None:
        """Valid pickup date passes validation and creates order."""
        with patch("orders.services.available_dates.timezone.localtime") as mock_now:
            # Wednesday 10:00, cutoff_days=1 → first available = Thursday (Feb 12)
            mock_now.return_value = self._mock_localtime(2026, 2, 11, 10)

            data = self._pickup_order_data()
            data["pickup_date"] = "2026-02-15"  # Sunday — within range

            response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 201)
