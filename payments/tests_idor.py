"""Tests for IDOR protection on payment views (SEC-03/SEC-04)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory


@override_settings(MOLLIE_API_KEY="test_mock_key")
class PaymentViewIDORTest(TestCase):
    """Verify that payment views enforce tenant isolation."""

    def setUp(self) -> None:
        """Create two tenants, each with a staff user and an order."""
        # Tenant A (fixture pk=1)
        self.tenant_a = Tenant.objects.get(pk=1)
        self.tenant_a.mollie_api_key = "test_mock_key"
        self.tenant_a.save(update_fields=["mollie_api_key"])
        self.user_a = User.objects.create_user(
            username="staff_a",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(
            user=self.user_a, tenant=self.tenant_a, role=TenantStaff.ROLE_EMPLOYEE
        )

        # Tenant B
        self.tenant_b = Tenant.objects.create(
            name="Bakkerij B",
            slug="bakkerij-b",
            mollie_api_key="test_mock_key",
        )
        self.user_b = User.objects.create_user(
            username="staff_b",
            password="testpass123",
            is_staff=True,
        )

        # Tenant B needs a "retail" PriceCategory (Customer.save() requires it)
        PriceCategory.objects.create(
            tenant=self.tenant_b,
            name="Retail",
            slug="retail",
            display_incl_vat=True,
        )

        # Shared fixture data
        self.location_a = PickupLocation.objects.create(
            name="Winkel A",
            type="shop",
            is_active=True,
            tenant=self.tenant_a,
        )
        self.location_b = PickupLocation.objects.create(
            name="Winkel B",
            type="shop",
            is_active=True,
            tenant=self.tenant_b,
        )
        customer_a = Customer.objects.create(
            name="Klant A",
            email="a@example.com",
            tenant=self.tenant_a,
        )
        customer_b = Customer.objects.create(
            name="Klant B",
            email="b@example.com",
            tenant=self.tenant_b,
        )
        self.order_a = Order.objects.create(
            tenant=self.tenant_a,
            customer=customer_a,
            pickup_location=self.location_a,
            pickup_date="2026-03-01",
            status="pending",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.order_b = Order.objects.create(
            tenant=self.tenant_b,
            customer=customer_b,
            pickup_location=self.location_b,
            pickup_date="2026-03-01",
            status="pending",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

    # --- create_payment_view ---

    @patch("payments.services.PaymentService.create_payment")
    def test_create_payment_own_tenant(self, mock_create: MagicMock) -> None:
        """Staff user can start payment for own tenant's order."""
        mock_payment = MagicMock()
        mock_create.return_value = (mock_payment, "https://checkout.mollie.com/test")

        self.client.login(username="staff_a", password="testpass123")
        response = self.client.get(
            f"/payments/create/{self.order_a.pk}/",
            SERVER_NAME="localhost",
        )
        self.assertEqual(response.status_code, 302)
        mock_create.assert_called_once()

    def test_create_payment_cross_tenant_blocked(self) -> None:
        """Staff user gets 404 when accessing another tenant's order."""
        self.client.login(username="staff_a", password="testpass123")
        response = self.client.get(
            f"/payments/create/{self.order_b.pk}/",
            SERVER_NAME="localhost",
        )
        self.assertEqual(response.status_code, 404)

    @patch("payments.services.PaymentService.create_payment")
    def test_create_payment_zonder_tenantstaff_geweigerd(self, mock_create: MagicMock) -> None:
        """Ingelogd zonder TenantStaff bij deze bakkerij (webshopklant, of staff van
        een andere bakkerij) start geen betaling (BTR-2026-0022)."""
        for username in ("klant_zonder_staff", "staff_b"):
            with self.subTest(username=username):
                if username == "klant_zonder_staff":
                    User.objects.create_user(username=username, password="testpass123")
                else:
                    TenantStaff.objects.create(
                        user=self.user_b, tenant=self.tenant_b, role=TenantStaff.ROLE_OWNER
                    )
                self.client.login(username=username, password="testpass123")
                response = self.client.get(
                    f"/payments/create/{self.order_a.pk}/",
                    SERVER_NAME="localhost",
                )
                self.assertEqual(response.status_code, 403)
        mock_create.assert_not_called()

    # --- payment_return_view ---

    def test_payment_return_own_tenant(self) -> None:
        """Staff user can view return page for own tenant's order."""
        self.client.login(username="staff_a", password="testpass123")
        response = self.client.get(
            f"/payments/return/{self.order_a.pk}/",
            SERVER_NAME="localhost",
        )
        self.assertEqual(response.status_code, 200)

    def test_payment_return_cross_tenant_blocked(self) -> None:
        """Staff user gets 404 when accessing another tenant's return page."""
        self.client.login(username="staff_a", password="testpass123")
        response = self.client.get(
            f"/payments/return/{self.order_b.pk}/",
            SERVER_NAME="localhost",
        )
        self.assertEqual(response.status_code, 404)
