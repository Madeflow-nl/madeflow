"""Tests for order list API: sorting, filtering, and tab counts."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, PickupLocation


class OrderListTestBase(TestCase):
    """Shared setup for order list tests."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="baker", password="testpass123", is_staff=True
        )
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.customer_a = Customer.objects.create(
            tenant=self.tenant, name="Aardvark Bakery", email="a@example.com"
        )
        self.customer_z = Customer.objects.create(
            tenant=self.tenant, name="Zebra Cafe", email="z@example.com"
        )
        self.location_a = PickupLocation.objects.create(name="Amsterdam", tenant=self.tenant)
        self.location_z = PickupLocation.objects.create(name="Zwolle", tenant=self.tenant)

    def _create_order(self, **kwargs: Any) -> Order:
        """Helper to create an order with sensible defaults."""
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer_a,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "pickup_location": self.location_a,
            "total": Decimal("25.00"),
            "is_seen": True,
            "fulfilment_type": "pickup",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def _api_get(self, params: dict[str, str] | None = None) -> dict[str, Any]:
        """GET the order list API and return parsed JSON."""
        url = reverse("orders:api_list")
        response = self.client.get(url, params or {})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")
        data: dict[str, Any] = response.json()
        return data


class OrderListSortTests(OrderListTestBase):
    """Tests for order list sorting via API."""

    def test_sort_by_location_asc(self) -> None:
        """Sort on location ascending works."""
        order_a = self._create_order(pickup_location=self.location_a)
        order_z = self._create_order(pickup_location=self.location_z)

        data = self._api_get({"sort": "pickup_location", "dir": "asc", "show_all": "true"})
        ids = [item["id"] for item in data["items"]]

        self.assertIn(order_a.id, ids)
        self.assertIn(order_z.id, ids)
        self.assertLess(ids.index(order_a.id), ids.index(order_z.id))

    def test_sort_by_customer_asc(self) -> None:
        """Sort on customer name ascending works."""
        order_a = self._create_order(customer=self.customer_a)
        order_z = self._create_order(customer=self.customer_z)

        data = self._api_get({"sort": "customer_name", "dir": "asc", "show_all": "true"})
        ids = [item["id"] for item in data["items"]]

        self.assertIn(order_a.id, ids)
        self.assertIn(order_z.id, ids)
        self.assertLess(ids.index(order_a.id), ids.index(order_z.id))

    def test_sort_by_total_asc(self) -> None:
        """Sort on total ascending works."""
        order_low = self._create_order(total=Decimal("10.00"))
        order_high = self._create_order(total=Decimal("100.00"))

        data = self._api_get({"sort": "total", "dir": "asc", "show_all": "true"})
        ids = [item["id"] for item in data["items"]]

        self.assertIn(order_low.id, ids)
        self.assertIn(order_high.id, ids)
        self.assertLess(ids.index(order_low.id), ids.index(order_high.id))

    def test_sort_direction_desc(self) -> None:
        """Sort direction desc works."""
        order_low = self._create_order(total=Decimal("10.00"))
        order_high = self._create_order(total=Decimal("100.00"))

        data = self._api_get({"sort": "total", "dir": "desc", "show_all": "true"})
        ids = [item["id"] for item in data["items"]]

        self.assertIn(order_low.id, ids)
        self.assertIn(order_high.id, ids)
        # High total should come before low total in desc order
        self.assertLess(ids.index(order_high.id), ids.index(order_low.id))

    def test_invalid_sort_ignored(self) -> None:
        """Unknown sort parameter is ignored (uses default sort)."""
        self._create_order()

        data = self._api_get({"sort": "invalid_field", "dir": "asc", "show_all": "true"})
        # Should not raise an error, just use default sort
        self.assertIn("items", data)


class OrderListFilterTests(OrderListTestBase):
    """Tests for order list filtering via API."""

    def test_split_parents_always_excluded(self) -> None:
        """Split parents are always filtered out."""
        regular_order = self._create_order(is_split_parent=False)
        self._create_order(is_split_parent=True)

        data = self._api_get({"show_all": "true"})
        ids = [item["id"] for item in data["items"]]

        self.assertIn(regular_order.id, ids)
        # Split parent should not appear in results
        for item in data["items"]:
            self.assertFalse(item["is_split_parent"])

    def test_dutch_status_labels_in_context(self) -> None:
        """status_choices still available on the shell page."""
        self._create_order()

        url = reverse("orders:list")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

        status_choices = response.context["status_choices"]
        labels = [label for value, label in status_choices]

        self.assertIn("In behandeling", labels)  # processing
        self.assertIn("Afgerond", labels)  # completed
        self.assertIn("Wacht op betaling", labels)  # pending

    def test_status_filter_works(self) -> None:
        """Filtering by status works."""
        processing_order = self._create_order(status="processing")
        self._create_order(status="completed")

        data = self._api_get({"status": "processing", "show_all": "true"})
        ids = [item["id"] for item in data["items"]]

        self.assertIn(processing_order.id, ids)
        for item in data["items"]:
            self.assertEqual(item["status"], "processing")

    def test_location_filter_works(self) -> None:
        """Filtering by pickup location works."""
        order_a = self._create_order(pickup_location=self.location_a)
        order_z = self._create_order(pickup_location=self.location_z)

        data = self._api_get({"pickup_location": str(self.location_a.id)})
        ids = [item["id"] for item in data["items"]]

        self.assertIn(order_a.id, ids)
        self.assertNotIn(order_z.id, ids)


class OrderListCustomerDateFilterTests(OrderListTestBase):
    """Customer filter skips default date range so all orders are returned."""

    def test_customer_filter_returns_orders_outside_default_date_range(self) -> None:
        """?customer=<id> returns orders regardless of pickup_date."""
        from datetime import timedelta

        today = timezone.localdate()
        old_date = today - timedelta(days=60)

        old_order = self._create_order(
            customer=self.customer_a, pickup_date=old_date, status="completed"
        )
        today_order = self._create_order(
            customer=self.customer_a, pickup_date=today, status="completed"
        )

        data = self._api_get(
            {
                "customer": str(self.customer_a.id),
                "show_all": "true",
            }
        )
        ids = [item["id"] for item in data["items"]]

        self.assertIn(old_order.id, ids)
        self.assertIn(today_order.id, ids)

    def test_default_date_range_still_applies_without_customer(self) -> None:
        """Without customer param, default date range filters as before."""
        from datetime import timedelta

        today = timezone.localdate()
        old_date = today - timedelta(days=60)

        self._create_order(pickup_date=old_date, status="completed")
        today_order = self._create_order(pickup_date=today)

        data = self._api_get({"show_all": "true"})
        ids = [item["id"] for item in data["items"]]

        self.assertIn(today_order.id, ids)
        # Old order should NOT appear (outside default date range)
        self.assertEqual(
            len([i for i in ids if i != today_order.id]),
            0,
            "Old orders should be filtered out by default date range",
        )

    def test_customer_filter_with_explicit_dates_respects_date_range(self) -> None:
        """?customer=<id>&from=<date>&to=<date> respects explicit dates."""
        from datetime import timedelta

        today = timezone.localdate()
        recent = today - timedelta(days=10)
        old_date = today - timedelta(days=60)

        old_order = self._create_order(
            customer=self.customer_a, pickup_date=old_date, status="completed"
        )
        recent_order = self._create_order(
            customer=self.customer_a, pickup_date=recent, status="completed"
        )

        data = self._api_get(
            {
                "customer": str(self.customer_a.id),
                "from": (today - timedelta(days=15)).isoformat(),
                "to": today.isoformat(),
                "show_all": "true",
            }
        )
        ids = [item["id"] for item in data["items"]]

        self.assertIn(recent_order.id, ids)
        self.assertNotIn(old_order.id, ids)


class OrderListDeliveryDateTests(OrderListTestBase):
    """Sorting and date-range filter must use delivery_date for delivery orders.

    Regression: until the effective_date fix, delivery orders had pickup_date
    NULL, so they clustered at one end of the sort and were always included by
    the date-range filter regardless of their actual delivery_date.
    """

    def _create_delivery_order(self, delivery_date: Any, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "fulfilment_type": "delivery",
            "pickup_date": None,
            "pickup_location": None,
            "delivery_date": delivery_date,
        }
        defaults.update(kwargs)
        return self._create_order(**defaults)

    def test_default_sort_interleaves_pickup_and_delivery_by_relevant_date(self) -> None:
        """Default sort orders pickup- and delivery-orders by their relevant date."""
        from datetime import timedelta

        today = timezone.localdate()
        pickup_today = self._create_order(pickup_date=today)
        delivery_tomorrow = self._create_delivery_order(delivery_date=today + timedelta(days=1))
        pickup_in_3 = self._create_order(pickup_date=today + timedelta(days=3))

        data = self._api_get({"show_all": "true", "to": (today + timedelta(days=7)).isoformat()})
        ids = [item["id"] for item in data["items"]]

        # Default sort is desc on effective_date, so latest date first.
        self.assertEqual(
            ids,
            [pickup_in_3.id, delivery_tomorrow.id, pickup_today.id],
            "Delivery orders must interleave with pickup orders by their relevant date",
        )

    def test_date_range_filter_excludes_delivery_outside_range(self) -> None:
        """Datumfilter respecteert delivery_date voor bezorgorders."""
        from datetime import timedelta

        today = timezone.localdate()
        delivery_in_range = self._create_delivery_order(delivery_date=today + timedelta(days=2))
        delivery_outside = self._create_delivery_order(delivery_date=today + timedelta(days=60))

        data = self._api_get(
            {
                "from": today.isoformat(),
                "to": (today + timedelta(days=7)).isoformat(),
                "show_all": "true",
            }
        )
        ids = [item["id"] for item in data["items"]]

        self.assertIn(delivery_in_range.id, ids)
        self.assertNotIn(
            delivery_outside.id,
            ids,
            "Delivery order outside the date range must be filtered out",
        )

    def test_dateless_orders_remain_visible_in_date_range(self) -> None:
        """Optie B: orders zonder pickup_date EN zonder delivery_date blijven zichtbaar."""
        from datetime import timedelta

        today = timezone.localdate()
        dateless = self._create_order(pickup_date=None, pickup_location=None)

        data = self._api_get(
            {
                "from": today.isoformat(),
                "to": (today + timedelta(days=7)).isoformat(),
                "show_all": "true",
            }
        )
        ids = [item["id"] for item in data["items"]]

        self.assertIn(dateless.id, ids)


class OrderListApiTests(OrderListTestBase):
    """Tests for order list API response format."""

    def test_api_returns_json(self) -> None:
        """API endpoint returns JSON response with correct structure."""
        self._create_order()

        data = self._api_get({"show_all": "true"})

        self.assertIn("items", data)
        self.assertIn("counts", data)
        self.assertIn("total", data)
        self.assertGreaterEqual(len(data["items"]), 1)

    def test_api_item_structure(self) -> None:
        """Each item in the API response has the expected fields."""
        self._create_order()

        data = self._api_get({"show_all": "true"})
        item = data["items"][0]

        expected_keys = {
            "id",
            "order_number",
            "customer_name",
            "status",
            "status_display",
            "status_badge",
            "pickup_date",
            "pickup_date_display",
            "pickup_location_name",
            "total",
            "has_notes",
            "is_split_parent",
            "split_parent_id",
            "split_index",
            "split_total",
            "can_select",
        }
        self.assertTrue(expected_keys.issubset(set(item.keys())))


class OrderListMarkSeenTests(OrderListTestBase):
    """De lijst markeert getoonde orders als gezien (mark_seen=1), kassa-views niet."""

    def test_mark_seen_marks_shown_orders_seen_but_response_still_shows_dot(self) -> None:
        """Met mark_seen=1 toont de response is_seen nog False (dot dit keer), maar de
        order is daarna in de DB gezien (dot weg de volgende keer)."""
        order = self._create_order(is_seen=False)

        data = self._api_get({"show_all": "true", "mark_seen": "1"})

        item = next(i for i in data["items"] if i["id"] == order.id)
        self.assertFalse(item["is_seen"], "deze view toont de dot nog")
        order.refresh_from_db()
        self.assertTrue(order.is_seen, "volgende keer is de order gezien")

    def test_no_mark_seen_param_leaves_orders_unseen(self) -> None:
        """Zonder mark_seen (zoals de kassa-views) blijft is_seen ongewijzigd."""
        order = self._create_order(is_seen=False)

        self._api_get({"show_all": "true"})

        order.refresh_from_db()
        self.assertFalse(order.is_seen, "kassa/andere callers markeren niet")
