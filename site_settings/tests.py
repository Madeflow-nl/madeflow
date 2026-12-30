"""
Tests for site settings models and services.
"""

from __future__ import annotations

from django.test import TestCase

from core.models import Tenant, TenantStaff

from .models import BakerySettings
from .services import get_bakery_settings


class BakerySettingsTests(TestCase):
    """Tests for BakerySettings per-tenant model."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        # Clean slate: remove any auto-created instance
        BakerySettings.objects.filter(tenant=self.tenant).delete()

    def test_load_creates_instance_if_missing(self) -> None:
        """Test that load() creates a default instance if none exists."""
        self.assertEqual(BakerySettings.objects.filter(tenant=self.tenant).count(), 0)

        settings = get_bakery_settings(self.tenant)
        self.assertIsNotNone(settings)
        self.assertEqual(BakerySettings.objects.filter(tenant=self.tenant).count(), 1)

        # Check default values
        self.assertEqual(settings.bakery_name, self.tenant.name)
        self.assertEqual(settings.country, "NL")

    def test_load_returns_existing_instance(self) -> None:
        """Test that load() returns existing instance if one exists."""
        settings1 = BakerySettings.objects.create(
            tenant=self.tenant,
            bakery_name="Test Bakery",
            address_line1="Test Street 1",
            postcode="1234 AB",
            city="Amsterdam",
            country="NL",
        )

        settings2 = get_bakery_settings(self.tenant)
        self.assertEqual(settings2.id, settings1.id)
        self.assertEqual(settings2.bakery_name, "Test Bakery")

    def test_one_per_tenant_enforcement_on_create(self) -> None:
        """Test that only one instance per tenant can exist (OneToOneField)."""
        BakerySettings.objects.create(
            tenant=self.tenant,
            bakery_name="First Bakery",
        )

        from django.db import IntegrityError

        with self.assertRaises(IntegrityError):
            BakerySettings.objects.create(
                tenant=self.tenant,
                bakery_name="Second Bakery",
            )

    def test_one_per_tenant_allow_update(self) -> None:
        """Test that updating existing instance is allowed."""
        settings = BakerySettings.objects.create(
            tenant=self.tenant,
            bakery_name="Test Bakery",
        )

        settings.bakery_name = "Updated Bakery"
        settings.save()

        settings.refresh_from_db()
        self.assertEqual(settings.bakery_name, "Updated Bakery")
        self.assertEqual(BakerySettings.objects.filter(tenant=self.tenant).count(), 1)

    def test_different_tenants_can_each_have_settings(self) -> None:
        """Test that different tenants can each have their own BakerySettings."""
        tenant_b = Tenant.objects.create(name="Koekenhuis", slug="koekenhuis", domain="")
        BakerySettings.objects.create(
            tenant=self.tenant,
            bakery_name="Bakery A",
        )
        BakerySettings.objects.create(
            tenant=tenant_b,
            bakery_name="Bakery B",
        )
        self.assertEqual(BakerySettings.objects.count(), 2)

    def test_footer_left_title_defaults_to_bakery_name(self) -> None:
        """Test that footer_left_title can be blank (will default to bakery_name in template)."""
        settings = BakerySettings.objects.create(
            tenant=self.tenant,
            bakery_name="My Bakery",
            footer_left_title="",
        )

        self.assertEqual(settings.footer_left_title, "")
        # Template will use bakery_name if footer_left_title is empty


class PackingSlipIntegrationTests(TestCase):
    """Regression tests for pack slip integration with BakerySettings."""

    def setUp(self) -> None:
        """Set up test data."""
        from datetime import date
        from decimal import Decimal

        from django.contrib.auth.models import User
        from django.utils import timezone

        from customers.models import Customer
        from orders.models import Order, OrderLine, PickupLocation
        from products.models import Product

        self.tenant = Tenant.load()

        # Create user
        self.user = User.objects.create_user(username="testuser", password="testpass123")
        self.user.is_staff = True
        self.user.save()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)

        # Create/update bakery settings (may already exist via auto-creation)
        self.bakery_settings, _ = BakerySettings.objects.update_or_create(
            tenant=self.tenant,
            defaults={
                "bakery_name": "Test Bakkerij",
                "address_line1": "Teststraat 42",
                "address_line2": "2e verdieping",
                "postcode": "1234 AB",
                "city": "Amsterdam",
                "country": "NL",
                "phone": "020-1234567",
                "email": "test@bakkerij.example",
                "footer_left_title": "Test Bakkerij",
                "footer_right_text": "Test certificering info.\n\nAlle bedragen zijn incl. BTW.",
            },
        )

        # Create customer
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Customer",
            email="customer@example.com",
        )

        # Create product
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Test Product",
            sku="TEST-001",
            is_active=True,
        )

        # Create pickup location
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Test Location",
            type="shop",
            is_active=True,
        )

        # Create order
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("20.00"),
        )

        # Create order line
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("10.00"),
            total_price=Decimal("20.00"),
        )

    def test_packing_slip_includes_bakery_settings(self) -> None:
        """Test that packing slip context includes bakery_settings."""
        from django.test import Client

        client = Client()
        client.force_login(self.user)

        response = client.get(f"/orders/{self.order.id}/packing-slip/")

        self.assertEqual(response.status_code, 200)
        # Check that bakery settings content is rendered
        self.assertContains(response, self.bakery_settings.bakery_name)
        self.assertContains(response, self.bakery_settings.address_line1)
        self.assertContains(response, self.bakery_settings.postcode)
        self.assertContains(response, self.bakery_settings.city)

        # Check footer right text
        self.assertContains(response, "Test certificering info")
        self.assertContains(response, "Alle bedragen zijn incl. BTW")

    def test_packing_slip_pdf_smoke_test(self) -> None:
        """Smoke test: packing slip endpoint returns a valid, non-trivial PDF."""
        from django.test import Client

        client = Client()
        client.force_login(self.user)

        response = client.get(f"/orders/{self.order.id}/packing-slip/?format=pdf")
        self.assertEqual(response.status_code, 200)
        self.assertIn("application/pdf", response["Content-Type"])
        pdf_bytes = response.content
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        renderer = getattr(response, "headers", {}).get("X-Packbon-Renderer", "")
        min_size = 2 * 1024 if renderer == "reportlab" else 10 * 1024
        self.assertGreater(len(pdf_bytes), min_size)

    def test_packing_slip_footer_left_title_fallback(self) -> None:
        """footer_left_title is no longer rendered on packing slips (keeps output clean)."""
        from django.test import Client

        client = Client()
        client.force_login(self.user)

        # Test with footer_left_title set
        self.bakery_settings.footer_left_title = "Custom Title"
        self.bakery_settings.save()

        response = client.get(f"/orders/{self.order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Custom Title")

        # Test with footer_left_title empty (should use bakery_name)
        self.bakery_settings.footer_left_title = ""
        self.bakery_settings.save()

        response = client.get(f"/orders/{self.order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.bakery_settings.bakery_name)
