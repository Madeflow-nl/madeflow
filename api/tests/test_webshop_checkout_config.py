"""Auto-gesplitst uit api/tests.py (3.2.4a tests-package split, 2026-05-03).

Imports zijn breed overgenomen uit het origineel; ruff trimt ongebruikte
tijdens pre-commit.
"""

from __future__ import annotations

from datetime import time
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from products.models import (
    PriceCategory,
    Product,
    ProductPrice,
    VatCategory,
)


class CheckoutConfigEndpointTest(TestCase):
    """Tests for the checkout-config endpoint."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.retail_category = PriceCategory.objects.get(slug="retail")

        # Create VAT categories
        self.vat_low, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            name="Laag",
            defaults={"slug": "laag", "rate": Decimal("0.09")},
        )
        self.vat_high, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            name="Hoog",
            defaults={"slug": "hoog", "rate": Decimal("0.21")},
        )

        # Create shipping product
        self.shipping_product = Product.objects.create(
            name="Verzendkosten",
            sku="SHIP01",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_high,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=self.shipping_product,
            category=self.retail_category,
            price=Decimal("6.95"),
        )

    def test_checkout_config_returns_200(self) -> None:
        """GET /api/checkout-config/ returns 200."""
        response = self.client.get("/api/checkout-config/")
        self.assertEqual(response.status_code, 200)

    def test_checkout_config_shipping_fee_price(self) -> None:
        """Retail toont incl btw: 6,95 excl op 21% wordt 8,41, wat de server rekent."""
        response = self.client.get("/api/checkout-config/")
        data = response.json()

        self.assertIn("shipping_fee", data)
        self.assertIsNotNone(data["shipping_fee"])
        self.assertEqual(data["shipping_fee"]["price"], "8.41")

    def test_checkout_config_shipping_fee_vat_rate(self) -> None:
        """Response contains correct shipping fee VAT rate."""
        response = self.client.get("/api/checkout-config/")
        data = response.json()

        self.assertEqual(data["shipping_fee"]["vat_rate"], "21.00")

    def test_checkout_config_vat_rates(self) -> None:
        """Response contains correct VAT rates for low and high categories."""
        response = self.client.get("/api/checkout-config/")
        data = response.json()

        self.assertIn("vat_rates", data)
        self.assertEqual(data["vat_rates"]["laag"], "9.00")
        self.assertEqual(data["vat_rates"]["hoog"], "21.00")

    def test_checkout_config_available_dates(self) -> None:
        """Response contains available dates in correct format."""
        response = self.client.get("/api/checkout-config/")
        data = response.json()

        self.assertIn("available_dates", data)
        self.assertIsInstance(data["available_dates"], list)
        self.assertGreater(len(data["available_dates"]), 0)

        first = data["available_dates"][0]
        self.assertIn("date", first)
        self.assertIn("day", first)
        self.assertRegex(first["date"], r"^\d{4}-\d{2}-\d{2}$")

    def test_checkout_config_no_shipping_product(self) -> None:
        """Response has null shipping_fee when no shipping product exists."""
        self.shipping_product.delete()

        response = self.client.get("/api/checkout-config/")
        data = response.json()

        self.assertIsNone(data["shipping_fee"])


class CheckoutConfigThresholdTests(TestCase):
    """Tests for checkout-config threshold cascade and shipping fee category lookup."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.free_shipping_threshold = Decimal("50.00")
        self.tenant.minimum_order_amount = Decimal("10.00")
        self.tenant.save()

        self.retail_category = PriceCategory.objects.get(slug="retail")

        # VAT categories
        self.vat_high, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            name="Hoog",
            defaults={"slug": "hoog", "rate": Decimal("0.21")},
        )

        # Shipping product with retail price
        self.shipping_product = Product.objects.create(
            name="Verzendkosten",
            sku="SHIP-THR",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_high,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=self.shipping_product,
            category=self.retail_category,
            price=Decimal("6.95"),
        )

    def test_guest_checkout_tenant_fallback(self) -> None:
        """Unauthenticated request returns tenant-level thresholds."""
        response = self.client.get("/api/checkout-config/")
        data = response.json()
        self.assertEqual(data["free_shipping_threshold"], "50.00")
        self.assertEqual(data["minimum_order_amount"], "10.00")

    def test_b2b_category_override(self) -> None:
        """Authenticated B2B user with category thresholds gets category values."""
        b2b_cat = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="horeca",
            name="Horeca",
            display_incl_vat=False,
            free_shipping_threshold=Decimal("100.00"),
            minimum_order_amount=Decimal("25.00"),
        )
        user = User.objects.create_user(username="b2b_cat", password="testpass")
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="Horeca Klant",
            email="horeca@example.com",
            price_category=b2b_cat,
        )
        CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
        )
        self.client.force_login(user)

        response = self.client.get("/api/checkout-config/")
        data = response.json()
        self.assertEqual(data["free_shipping_threshold"], "100.00")
        self.assertEqual(data["minimum_order_amount"], "25.00")

    def test_b2b_account_override(self) -> None:
        """Authenticated B2B user with account overrides gets account values."""
        b2b_cat = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="horeca2",
            name="Horeca 2",
            display_incl_vat=False,
            free_shipping_threshold=Decimal("100.00"),
            minimum_order_amount=Decimal("25.00"),
        )
        user = User.objects.create_user(username="b2b_acc", password="testpass")
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="Account Klant",
            email="acc@example.com",
            price_category=b2b_cat,
        )
        CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
            free_shipping_threshold_override=Decimal("200.00"),
            minimum_order_amount_override=Decimal("5.00"),
        )
        self.client.force_login(user)

        response = self.client.get("/api/checkout-config/")
        data = response.json()
        self.assertEqual(data["free_shipping_threshold"], "200.00")
        self.assertEqual(data["minimum_order_amount"], "5.00")

    def test_b2b_no_overrides_tenant_fallback(self) -> None:
        """B2B user without category/account overrides gets tenant values."""
        b2b_cat = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="horeca3",
            name="Horeca 3",
            display_incl_vat=False,
            # No threshold overrides
        )
        user = User.objects.create_user(username="b2b_fb", password="testpass")
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="Fallback Klant",
            email="fb@example.com",
            price_category=b2b_cat,
        )
        CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
        )
        self.client.force_login(user)

        response = self.client.get("/api/checkout-config/")
        data = response.json()
        self.assertEqual(data["free_shipping_threshold"], "50.00")
        self.assertEqual(data["minimum_order_amount"], "10.00")

    def test_response_format_unchanged(self) -> None:
        """Response keys and value types are unchanged."""
        response = self.client.get("/api/checkout-config/")
        data = response.json()
        self.assertIn("shipping_fee", data)
        self.assertIn("free_shipping_threshold", data)
        self.assertIn("minimum_order_amount", data)
        self.assertIn("vat_rates", data)
        self.assertIn("available_dates", data)
        self.assertIn("vacation_message", data)
        # Values are strings or None
        self.assertIsInstance(data["free_shipping_threshold"], (str, type(None)))
        self.assertIsInstance(data["minimum_order_amount"], (str, type(None)))

    def test_b2b_shipping_fee_uses_category_price(self) -> None:
        """B2B category with its own shipping fee price gets that price."""
        b2b_cat = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="horeca4",
            name="Horeca 4",
            display_incl_vat=False,
        )
        ProductPrice.objects.create(
            product=self.shipping_product,
            category=b2b_cat,
            price=Decimal("4.50"),
        )
        user = User.objects.create_user(username="b2b_ship", password="testpass")
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="Ship Klant",
            email="ship@example.com",
            price_category=b2b_cat,
        )
        CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
        )
        self.client.force_login(user)

        response = self.client.get("/api/checkout-config/")
        data = response.json()
        self.assertEqual(data["shipping_fee"]["price"], "4.50")

    def test_shipping_fee_fallback_to_default(self) -> None:
        """Category without shipping fee price falls back to default category price."""
        b2b_cat = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="horeca5",
            name="Horeca 5",
            display_incl_vat=False,
            # No ProductPrice for shipping product
        )
        user = User.objects.create_user(username="b2b_sfb", password="testpass")
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="SFB Klant",
            email="sfb@example.com",
            price_category=b2b_cat,
        )
        CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
        )
        self.client.force_login(user)

        response = self.client.get("/api/checkout-config/")
        data = response.json()
        # Falls back to default (retail) price
        self.assertEqual(data["shipping_fee"]["price"], "6.95")


@override_settings(ROOT_URLCONF="shop.urls")
class CheckoutConfigCutoffTimeTest(MadeFlowTestCase):
    """checkout-config response includes cutoff_time."""

    def test_checkout_config_includes_cutoff_time_when_set(self) -> None:
        """cutoff_time is returned as string when tenant has it set."""

        self.tenant.cutoff_time = time(16, 0)
        self.tenant.save()
        response = self.client.get("/api/checkout-config/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["cutoff_time"], "16:00:00")

    def test_checkout_config_cutoff_time_null_when_unset(self) -> None:
        """cutoff_time is null when tenant has no cutoff_time."""
        self.tenant.cutoff_time = None
        self.tenant.save()
        response = self.client.get("/api/checkout-config/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIsNone(data["cutoff_time"])
