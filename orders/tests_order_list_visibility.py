"""
Tests for order list visibility, date defaults, and filter contracts.

Split from orders/tests.py — pure move, no logic changes.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.utils import get_default_order_date_range
from products.models import PriceCategory


class OrdersListVisibilityTests(TestCase):
    """Tests for Orders list visibility and B2B-specific behaviour."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(username="listuser", password="testpass123")
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="listuser", password="testpass123")

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="B2B Klant",
            email="b2b@example.com",
            phone="010-0000000",
        )

    def test_order_with_null_pickup_location_is_visible_in_list(self) -> None:
        """Order without pickup_location should still appear in Orders overview."""
        today = date.today()

        order = Order.objects.create(
            tenant=self.tenant,
            order_number="2001",
            customer=self.customer,
            pickup_date=today,
            pickup_location=None,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.34"),
            payment_method="on_account",
        )

        # Shell template loads OK
        response = self.client.get("/orders/")
        self.assertEqual(response.status_code, 200)

        # Order appears in the JSON API
        api_response = self.client.get(f"/orders/api/list/?from={today}&to={today}")
        data = api_response.json()
        order_numbers = [item["order_number"] for item in data["items"]]
        self.assertIn("2001", order_numbers)
        # Order without location should have empty location name
        item = next(i for i in data["items"] if i["order_number"] == "2001")
        self.assertEqual(item["pickup_location_name"], "")

        # Detail view shows payment method label and total incl. VAT
        detail_response = self.client.get(f"/orders/{order.id}/")
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, "Op rekening")
        self.assertContains(detail_response, "€ 12,34")  # filter bedrag: nl met spatie en komma

    def test_orders_list_uses_billing_company_for_customer_column_when_present(self) -> None:
        """
        The frontend Orders list 'Customer' column must use billing_company
        when it is present, instead of the (possibly outdated) Customer.name.

        Regression example where:
        - billing_company = 'Natuurwinkel De Akker'
        - billing_name = 'Sarah -'
        - customer.name = 'Sarah -'
        """
        today = timezone.localdate()

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=None,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            billing_company="Natuurwinkel De Akker",
            billing_name="Sarah -",
        )

        response = self.client.get("/orders/")
        self.assertEqual(response.status_code, 200)

        # Data is now loaded via JSON API, so check the API endpoint
        api_response = self.client.get(f"/orders/api/list/?from={today}&to={today}")
        data = api_response.json()
        names = [item["customer_name"] for item in data["items"]]
        self.assertIn("Natuurwinkel De Akker", names)
        self.assertNotIn("Sarah -", names)

    def test_order_list_api_returns_paginated_json(self) -> None:
        """Order list API should return paginated JSON with items."""
        today = date.today()
        date_window = f"&from={today}&to={today}"

        for _i in range(250):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                pickup_date=today,
                pickup_location=None,
                status="processing",
                order_date=timezone.now(),
                total=Decimal("10.00"),
            )

        response = self.client.get(f"/orders/api/list/?limit=200&offset=0{date_window}")
        self.assertEqual(response.status_code, 200)

        data = response.json()
        self.assertIn("items", data)
        self.assertIn("counts", data)
        self.assertIn("total", data)

        # Should return max 200 items
        self.assertEqual(len(data["items"]), 200)
        self.assertEqual(data["total"], 250)

        # Load more (offset=200)
        response2 = self.client.get(f"/orders/api/list/?limit=200&offset=200{date_window}")
        data2 = response2.json()
        self.assertEqual(len(data2["items"]), 50)
        self.assertEqual(data2["total"], 250)

    def test_order_list_api_tab_counts(self) -> None:
        """Order list API should return correct tab counts."""
        today = date.today()

        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=None,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=None,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            notes="Heeft opmerking",
        )

        response = self.client.get(f"/orders/api/list/?show_all=true&from={today}&to={today}")
        data = response.json()
        # counts.new should include pending orders
        self.assertGreaterEqual(data["counts"]["new"], 1)
        # counts.remarks should include orders with notes
        self.assertGreaterEqual(data["counts"]["remarks"], 1)

    def test_order_list_api_respects_date_filters(self) -> None:
        """Order list API should respect date query filters."""
        today = date.today()
        tomorrow = today + timedelta(days=1)

        for _i in range(100):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                pickup_date=today,
                pickup_location=None,
                status="processing",
                order_date=timezone.now(),
                total=Decimal("10.00"),
            )

        for _i in range(100):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                pickup_date=tomorrow,
                pickup_location=None,
                status="processing",
                order_date=timezone.now(),
                total=Decimal("10.00"),
            )

        # Request with date filter for today only
        response = self.client.get(
            f"/orders/api/list/?offset=0&limit=200&from={today.isoformat()}&to={today.isoformat()}"
        )
        self.assertEqual(response.status_code, 200)

        data = response.json()
        self.assertEqual(len(data["items"]), 100)
        self.assertEqual(data["total"], 100)


class OrderListCompletedVisibilityTests(TestCase):
    """Afgeronde (completed) bestellingen blijven zichtbaar in de standaardlijst
    (grijs in de UI) en zakken altijd naar onderen. Andere terminal-statuses
    (cancelled/refunded/pending) blijven verborgen tenzij show_all."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(username="completeduser", password="testpass123")
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="completeduser", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Klant",
            email="k@example.com",
            phone="010-0000000",
        )

    def _order(self, status: str, pickup_date: date, number: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            order_number=number,
            customer=self.customer,
            pickup_date=pickup_date,
            pickup_location=None,
            status=status,
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

    def _list_numbers(self, start: date, end: date) -> list[str]:
        resp = self.client.get(
            f"/orders/api/list/?from={start.isoformat()}&to={end.isoformat()}&limit=200"
        )
        self.assertEqual(resp.status_code, 200)
        return [item["order_number"] for item in resp.json()["items"]]

    def test_completed_visible_by_default(self) -> None:
        """Completed order verschijnt in de lijst zonder show_all."""
        today = date.today()
        self._order("completed", today, "3001")
        self.assertIn("3001", self._list_numbers(today, today))

    def test_completed_sorts_to_bottom(self) -> None:
        """Completed zakt onderaan, ook al heeft het een latere (normaal hoger
        sorterende) afhaaldatum dan de actieve order."""
        today = date.today()
        tomorrow = today + timedelta(days=1)
        self._order("processing", today, "3002")
        self._order("completed", tomorrow, "3003")
        numbers = self._list_numbers(today, tomorrow)
        self.assertLess(numbers.index("3002"), numbers.index("3003"))
        self.assertEqual(numbers[-1], "3003")

    def test_other_terminal_statuses_hidden_by_default(self) -> None:
        """Cancelled/refunded/pending blijven verborgen zonder show_all."""
        today = date.today()
        self._order("cancelled", today, "3004")
        self._order("pending", today, "3005")
        self._order("refunded", today, "3006")
        numbers = self._list_numbers(today, today)
        self.assertNotIn("3004", numbers)
        self.assertNotIn("3005", numbers)
        self.assertNotIn("3006", numbers)

    def test_completed_without_date_does_not_flood_window(self) -> None:
        """Regressie: een afgeronde order ZONDER datum (Woo-import: status
        completed, pickup_date/delivery_date leeg) mag niet in het weekoverzicht
        verschijnen. De 'altijd tonen zonder datum'-uitzondering is bedoeld voor
        nog-in-te-plannen actieve orders, niet voor afgeronde historie."""
        today = date.today()
        tomorrow = today + timedelta(days=1)

        # Afgeronde import zonder datum: moet buiten het venster blijven.
        Order.objects.create(
            tenant=self.tenant,
            order_number="WOO-9001",
            customer=self.customer,
            pickup_date=None,
            pickup_location=None,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        # Actieve order zonder datum: blijft altijd zichtbaar (nog in te plannen).
        Order.objects.create(
            tenant=self.tenant,
            order_number="3007",
            customer=self.customer,
            pickup_date=None,
            pickup_location=None,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

        numbers = self._list_numbers(today, tomorrow)
        self.assertNotIn("WOO-9001", numbers)
        self.assertIn("3007", numbers)

    def test_completed_with_date_in_window_still_visible(self) -> None:
        """Een afgeronde order MET een datum in het venster blijft wel zichtbaar
        (grijs, onderaan): de fix raakt alleen datumloze afgeronde orders."""
        today = date.today()
        self._order("completed", today, "3008")
        self.assertIn("3008", self._list_numbers(today, today))


class OrderListDateDefaultTests(TestCase):
    """Tests for the default Orders list date range (from/to)."""

    def test_default_range_monday_to_sunday(self) -> None:
        """When today is Monday, default range should be Mon -> upcoming Sunday."""
        monday = date(2025, 1, 13)  # Monday
        start, end = get_default_order_date_range(monday)
        self.assertEqual(start, monday)
        self.assertEqual(end, date(2025, 1, 19))  # Upcoming Sunday

    def test_default_range_sunday_to_sunday(self) -> None:
        """When today is Sunday, default range should be that Sunday only."""
        sunday = date(2025, 1, 19)  # Sunday
        start, end = get_default_order_date_range(sunday)
        self.assertEqual(start, sunday)
        self.assertEqual(end, sunday)


class OrderListFilterContractTests(TestCase):
    """
    Contract test: filtering op /orders/ (server-side).
    Assert alleen op resultaatset (context['orders']), niet op HTML.
    """

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.user = User.objects.create_user(username="filter_tester", password="pw123")
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.force_login(self.user)

    def _make(self, model: Any, seq: int, **overrides: Any) -> Any:
        """
        Minimal factory: vult required non-FK velden automatisch.
        Required ForeignKeys moeten expliciet in overrides.
        """
        from django.db import models
        from django.utils import timezone

        data: dict[str, Any] = {}
        for f in model._meta.fields:
            if f.primary_key and getattr(f, "auto_created", False):
                continue
            if f.name in overrides:
                continue
            if (
                f.has_default()
                or getattr(f, "auto_now", False)
                or getattr(f, "auto_now_add", False)
            ):
                continue
            if f.null or getattr(f, "blank", False):
                continue

            if isinstance(f, models.ForeignKey):
                raise AssertionError(
                    f"Required FK '{model.__name__}.{f.name}' not provided to _make(...). "
                    f"Pass it explicitly via overrides."
                )

            if f.choices:
                data[f.name] = f.choices[0][0]
            elif isinstance(f, models.CharField | models.TextField | models.SlugField):
                base = f"test-{model.__name__.lower()}-{seq}-{f.name}"
                data[f.name] = base[: getattr(f, "max_length", 255)]
            elif isinstance(f, models.BooleanField):
                data[f.name] = False
            elif isinstance(f, models.IntegerField):
                data[f.name] = seq
            elif isinstance(f, models.DecimalField):
                data[f.name] = Decimal("1.00")
            elif isinstance(f, models.DateField):
                data[f.name] = date.today()
            elif isinstance(f, models.DateTimeField):
                data[f.name] = timezone.now()
            elif isinstance(f, models.JSONField):
                data[f.name] = {}
            else:
                data[f.name] = str(seq)

        data.update(overrides)
        return model.objects.create(**data)

    def test_order_list_filters_return_expected_orders(self) -> None:
        today = date.today()
        tomorrow = today + timedelta(days=1)

        loc_a = self._make(PickupLocation, 1, name="Loc A", is_active=True, tenant=self.tenant)
        loc_b = self._make(PickupLocation, 2, name="Loc B", is_active=True, tenant=self.tenant)
        retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        cust_a = self._make(Customer, 1, name="Cust A", price_category=retail, tenant=self.tenant)
        cust_b = self._make(Customer, 2, name="Cust B", price_category=retail, tenant=self.tenant)

        o1 = self._make(
            Order,
            1,
            tenant=self.tenant,
            status="processing",
            pickup_date=today,
            pickup_location=loc_a,
            customer=cust_a,
            order_date=timezone.now(),
        )
        self._make(
            Order,
            2,
            tenant=self.tenant,
            status="completed",
            pickup_date=today,
            pickup_location=loc_a,
            customer=cust_a,
            order_date=timezone.now(),
        )
        self._make(
            Order,
            3,
            tenant=self.tenant,
            status="processing",
            pickup_date=tomorrow,
            pickup_location=loc_b,
            customer=cust_a,
            order_date=timezone.now(),
        )
        o4 = self._make(
            Order,
            4,
            tenant=self.tenant,
            status="processing",
            pickup_date=today,
            pickup_location=loc_a,
            customer=cust_b,
            order_date=timezone.now(),
        )

        resp = self.client.get(
            "/orders/api/list/",
            {
                "status": "processing",
                "pickup_location": loc_a.pk,
                "from": today.isoformat(),
                "to": today.isoformat(),
                "show_all": "true",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert {item["id"] for item in data["items"]} == {o1.pk, o4.pk}

        resp2 = self.client.get(
            "/orders/api/list/",
            {
                "status": "processing",
                "pickup_location": loc_a.pk,
                "customer": cust_a.pk,
                "from": today.isoformat(),
                "to": today.isoformat(),
                "show_all": "true",
            },
        )
        assert resp2.status_code == 200
        data2 = resp2.json()
        assert {item["id"] for item in data2["items"]} == {o1.pk}
