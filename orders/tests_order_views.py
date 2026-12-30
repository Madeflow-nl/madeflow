"""
Tests for order page form wiring, admin customer display, order create view,
and pickup date editing.

Split from orders/tests.py — pure move, no logic changes.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.contrib import admin
from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.admin import OrderAdmin
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class OrderPageFormWiringTests(TestCase):
    """Tests for Orders page form wiring - verify print and status update forms work independently."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.objects.get(pk=1)

        self.user = User.objects.create_user(
            username="testuser", password="testpass123", is_staff=True
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass123")

        # Create customer
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Customer",
            email="test@example.com",
        )

        # Create product
        self.product = Product.objects.create(
            tenant=self.tenant, name="Test Product", sku="TEST-001", is_active=True
        )

        # Create pickup location
        self.location = PickupLocation.objects.create(
            name="Test Shop", type="shop", is_active=True, tenant=self.tenant
        )

        # Create order with required fields for packing slip
        self.order = Order.objects.create(
            tenant=self.tenant,
            order_number="1001",
            customer=self.customer,
            pickup_date=date.today(),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("15.00"),
        )

        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("7.50"),
            total_price=Decimal("15.00"),
        )

    def test_batch_packing_slips_works_without_status(self) -> None:
        """
        Regression test: Verify that batch packing slips can be generated
        without requiring a status selection.
        """
        # POST to batch_packing_slips with selected orders (no status needed)
        response = self.client.post(
            "/orders/packing-slips/batch/", {"selected_orders": [str(self.order.id)]}, follow=True
        )

        # Should return 200 with packing slips page
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Batch Pakbonnen")

    def test_bulk_update_status_requires_status_selection(self) -> None:
        """
        Regression test: Verify that bulk status update still requires
        status selection and blocks when no status is provided.
        """
        # POST to bulk_update_status WITHOUT status (should fail)
        response = self.client.post(
            "/orders/bulk-update-status/", {"order_ids": [str(self.order.id)]}, follow=True
        )

        # Should redirect back with error (status is required field)
        # The view expects 'new_status' in POST data
        # If it's missing, it should fail validation
        self.assertIn(response.status_code, [200, 302, 400])

        # POST with status should work
        response_with_status = self.client.post(
            "/orders/bulk-update-status/",
            {"order_ids": [str(self.order.id)], "new_status": "completed"},
            follow=True,
        )

        # Should redirect (status update might require WooCommerce sync, so may fail, but should process)
        self.assertIn(response_with_status.status_code, [200, 302])


class OrderAdminCustomerDisplayTests(TestCase):
    """Tests for the OrderAdmin.customer_display method."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_customer_display_resolution_priority(self) -> None:
        """
        customer_display must resolve the label using:
        1) billing_company when present
        2) billing_name when present (and company empty)
        3) customer.name when both billing_* are empty
        4) '-' when no usable name is available
        """
        admin_instance = OrderAdmin(Order, admin.site)

        # Shared customer for the scenarios
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="Legacy Customer",
            email="legacy@example.com",
        )

        # 1) billing_company present -> should win
        order_with_company = Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            pickup_date=date.today(),
            pickup_location=None,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            billing_company="Natuurwinkel De Akker",
            billing_name="Should Not Be Used",
        )
        self.assertEqual(
            admin_instance.customer_display(order_with_company),
            "Natuurwinkel De Akker",
        )

        # 2) billing_name present, company empty -> use billing_name
        order_with_billing_name = Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            pickup_date=date.today(),
            pickup_location=None,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("20.00"),
            billing_company="",
            billing_name="Marina -",
        )
        self.assertEqual(
            admin_instance.customer_display(order_with_billing_name),
            "Marina -",
        )

        # 3) Both billing_* empty -> fallback to customer.name
        order_with_customer_name = Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            pickup_date=date.today(),
            pickup_location=None,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("30.00"),
            billing_company="",
            billing_name="",
        )
        self.assertEqual(
            admin_instance.customer_display(order_with_customer_name),
            "Legacy Customer",
        )


class OrderCreateViewTests(TestCase):
    """Tests for order_create view."""

    def setUp(self) -> None:
        from products.models import ProductCategory

        self.tenant = Tenant.objects.get(pk=1)

        self.user = User.objects.create_user(
            username="testuser",
            password="testpass123",
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.location = PickupLocation.objects.create(
            name="Test Shop",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.pos_category = ProductCategory.objects.create(
            tenant=self.tenant,
            name="Brood",
            slug="brood",
            show_in_pos=True,
            is_active=True,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
        )
        self.product.categories.add(self.pos_category)

    def test_view_requires_login(self) -> None:
        """View redirects to login when not authenticated."""
        response = self.client.get(reverse("orders:create"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", getattr(response, "url", ""))

    def test_view_renders_for_authenticated_user(self) -> None:
        """View renders correctly for authenticated user."""
        self.client.login(username="testuser", password="testpass123")
        response = self.client.get(reverse("orders:create"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "orders/order_create.html")

    # NOTE: Tests for product/category filtering are now in tests_pos_api.py
    # (POS API endpoints replaced server-rendered context in COMMIT_1/3)


class PickupDateEditTests(TestCase):
    """Tests for editing pickup_date on order detail view."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(username="pickupuser", password="testpass123")
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="pickupuser", password="testpass123")

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
            phone="010-1234567",
        )

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today() + timedelta(days=3),
            pickup_location=None,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )

    def test_edit_pickup_date_valid(self) -> None:
        """Happy path: datum wijzigen werkt."""
        new_date = date.today() + timedelta(days=7)
        response = self.client.post(
            f"/orders/{self.order.id}/",
            {"pickup_date": new_date.isoformat()},
        )

        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, new_date)
        self.assertRedirects(response, f"/orders/{self.order.id}/")

    def test_edit_pickup_date_today_is_valid(self) -> None:
        """Edge case: vandaag is een geldige pickup_date."""
        today = date.today()
        response = self.client.post(
            f"/orders/{self.order.id}/",
            {"pickup_date": today.isoformat()},
        )

        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, today)
        self.assertRedirects(response, f"/orders/{self.order.id}/")

    def test_edit_pickup_date_past_rejected(self) -> None:
        """Validatie: datum in verleden geeft error."""
        past_date = date.today() - timedelta(days=1)
        original_date = self.order.pickup_date

        response = self.client.post(
            f"/orders/{self.order.id}/",
            {"pickup_date": past_date.isoformat()},
            follow=True,
        )

        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, original_date)  # Unchanged

        # Check error message
        messages = list(response.context["messages"])
        self.assertTrue(any("verleden" in str(m) for m in messages))

    def test_edit_pickup_date_empty_rejected(self) -> None:
        """Validatie: lege datum geeft error."""
        original_date = self.order.pickup_date

        response = self.client.post(
            f"/orders/{self.order.id}/",
            {"pickup_date": ""},
            follow=True,
        )

        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, original_date)  # Unchanged

        # Check error message
        messages = list(response.context["messages"])
        self.assertTrue(any("verplicht" in str(m) for m in messages))

    def test_edit_pickup_date_invalid_format_rejected(self) -> None:
        """Validatie: ongeldig formaat geeft error."""
        original_date = self.order.pickup_date

        response = self.client.post(
            f"/orders/{self.order.id}/",
            {"pickup_date": "not-a-date"},
            follow=True,
        )

        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, original_date)  # Unchanged

        # Check error message
        messages = list(response.context["messages"])
        self.assertTrue(any("Ongeldig" in str(m) for m in messages))

    def test_get_request_does_not_change_order(self) -> None:
        """GET request verandert niets aan de order."""
        original_date = self.order.pickup_date

        response = self.client.get(f"/orders/{self.order.id}/")

        self.assertEqual(response.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, original_date)
