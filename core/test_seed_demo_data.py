"""Tests for seed_demo_data management command."""

from __future__ import annotations

from io import StringIO
from typing import Any
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings, tag

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductPrice,
    VatCategory,
)

# Expected counts after seeding
EXPECTED_PRODUCTS = 61  # 49 parents + 12 variants
EXPECTED_PRODUCT_PRICES = 61  # one retail price per product
EXPECTED_CATEGORIES = 5
EXPECTED_LOCATIONS = 4
EXPECTED_CUSTOMERS = 25  # 20 retail + 5 business


def _bereid_demotenant_voor() -> Tenant:
    tenant = Tenant.load()
    tenant.is_demo = True
    tenant.save(update_fields=["is_demo"])
    PriceCategory.objects.get_or_create(tenant=tenant, slug="retail", defaults={"name": "Retail"})
    return tenant


def _customer_save_met_tenant() -> Any:
    """Patch Customer.save to auto-assign tenant when missing.

    The seed_demo_data command creates Customers without tenant=
    and we cannot modify production code.
    """
    _original_save = Customer.save

    def _save_with_tenant(instance: Customer, *args: object, **kwargs: object) -> None:
        if not instance.tenant_id:
            instance.tenant = Tenant.load()
        _original_save(instance, *args, **kwargs)

    return patch.object(Customer, "save", _save_with_tenant)


# Seeden kost 15-25 s per keer. De parallelle runner verdeelt per testklasse over de kernen,
# dus de trage tests staan in losse klassen (die draaien naast elkaar), en de tests die alleen
# de uitkomst van één seed bekijken delen die seed via setUpTestData.


class _SeedDemoDataBase(TestCase):
    def setUp(self) -> None:
        self.tenant = _bereid_demotenant_voor()
        patcher = _customer_save_met_tenant()
        patcher.start()
        self.addCleanup(patcher.stop)


@tag("slow", "seed")
class SeedDemoDataResultTest(TestCase):
    """Eén seed, meerdere tests die alleen de uitkomst bekijken."""

    tenant: Tenant
    seed_output: str

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = _bereid_demotenant_voor()
        out = StringIO()
        with _customer_save_met_tenant():
            call_command("seed_demo_data", f"--tenant-id={cls.tenant.pk}", "--force", stdout=out)
        cls.seed_output = out.getvalue()

    def test_seed_creates_all_data(self) -> None:
        """Verify that seed_demo_data creates all expected records."""
        # Check counts
        self.assertEqual(VatCategory.objects.count(), 3)
        self.assertEqual(PriceCategory.objects.count(), 2)
        self.assertEqual(ProductCategory.objects.count(), EXPECTED_CATEGORIES)
        self.assertEqual(Product.objects.count(), EXPECTED_PRODUCTS)
        self.assertEqual(ProductPrice.objects.count(), EXPECTED_PRODUCT_PRICES)
        self.assertEqual(PickupLocation.objects.count(), EXPECTED_LOCATIONS)
        self.assertEqual(Customer.objects.count(), EXPECTED_CUSTOMERS)
        # Orders are generated dynamically based on an 18-month window
        self.assertGreater(Order.objects.count(), 100)

        # Verify output contains success message
        output = self.seed_output
        self.assertIn("Demo data seeded successfully!", output)

    def test_order_statuses_are_correct(self) -> None:
        """Verify that orders have a valid distribution of statuses after seeding."""
        # Most orders should be completed
        completed = Order.objects.filter(status="completed").count()
        total = Order.objects.count()
        self.assertGreater(completed, total * 0.5)

        # Some orders should be pending or processing (recent orders)
        active = Order.objects.filter(status__in=["pending", "processing", "ready_pickup"]).count()
        self.assertGreater(active, 0)

    def test_products_have_correct_categories(self) -> None:
        """Verify that products are assigned to correct categories."""
        # Desembrood should be in brood
        desembrood = Product.objects.get(sku="BRD-001")
        cat_slugs = list(desembrood.categories.values_list("slug", flat=True))
        self.assertEqual(cat_slugs, ["brood"])

        # Speculaas should be in seizoen-en-specials
        speculaas = Product.objects.get(sku="SEI-003")
        speculaas_cat_slugs = set(speculaas.categories.values_list("slug", flat=True))
        self.assertEqual(speculaas_cat_slugs, {"seizoen-en-specials"})

    def test_locations_have_phone_and_hours(self) -> None:
        """Verify that pickup locations have phone and opening_hours fields."""
        # Bakkerij De Volle Halm should have phone and hours
        bakkerij = PickupLocation.objects.get(name="Bakkerij De Volle Halm")
        self.assertEqual(bakkerij.phone, "030-1234567")
        self.assertEqual(bakkerij.opening_hours, "Ma-Za 7:00-17:00")
        self.assertEqual(bakkerij.open_days, [1, 2, 3, 4, 5, 6])

        # Markt Centrum should have empty phone
        markt = PickupLocation.objects.get(name="Markt Centrum")
        self.assertEqual(markt.phone, "")
        self.assertEqual(markt.opening_hours, "Wo+Za 8:00-14:00")

        # Boerenmarkt Noord should have specific open_days
        boerenmarkt = PickupLocation.objects.get(name="Boerenmarkt Noord")
        self.assertEqual(boerenmarkt.open_days, [5])


@tag("slow", "seed")
class SeedDemoDataTest(_SeedDemoDataBase):
    """Tests for the seed_demo_data management command."""

    def test_seed_is_idempotent(self) -> None:
        """Verify that running seed_demo_data twice produces the same counts."""
        out1 = StringIO()
        out2 = StringIO()

        # Run twice
        call_command("seed_demo_data", f"--tenant-id={self.tenant.pk}", "--force", stdout=out1)
        first_order_count = Order.objects.count()

        call_command("seed_demo_data", f"--tenant-id={self.tenant.pk}", "--force", stdout=out2)

        # Counts should remain the same
        self.assertEqual(VatCategory.objects.count(), 3)
        self.assertEqual(PriceCategory.objects.count(), 2)
        self.assertEqual(ProductCategory.objects.count(), EXPECTED_CATEGORIES)
        self.assertEqual(Product.objects.count(), EXPECTED_PRODUCTS)
        self.assertEqual(ProductPrice.objects.count(), EXPECTED_PRODUCT_PRICES)
        self.assertEqual(PickupLocation.objects.count(), EXPECTED_LOCATIONS)
        self.assertEqual(Customer.objects.count(), EXPECTED_CUSTOMERS)
        self.assertEqual(Order.objects.count(), first_order_count)

        # Second run should indicate items exist
        output2 = out2.getvalue()
        self.assertIn("exists", output2)

    def test_seed_requires_debug_or_force(self) -> None:
        """Verify that seed_demo_data fails when DEBUG=False without --force."""
        with patch("core.management.commands.seed_demo_data.settings") as mock_settings:
            mock_settings.DEBUG = False

            with self.assertRaises(CommandError) as ctx:
                call_command("seed_demo_data", f"--tenant-id={self.tenant.pk}")

            self.assertIn("DEBUG=True", str(ctx.exception))
            self.assertIn("--force", str(ctx.exception))

    @override_settings(DEBUG=False)
    def test_seed_with_force_flag_bypasses_debug_check(self) -> None:
        """Verify that --force flag allows running when DEBUG=False."""
        out = StringIO()

        # Should not raise with --force
        call_command("seed_demo_data", f"--tenant-id={self.tenant.pk}", "--force", stdout=out)

        self.assertEqual(VatCategory.objects.count(), 3)
        self.assertIn("Demo data seeded successfully!", out.getvalue())

    def test_no_seed_requires_clear(self) -> None:
        """Verify that --no-seed requires --clear flag."""
        with self.assertRaises(CommandError) as ctx:
            call_command("seed_demo_data", f"--tenant-id={self.tenant.pk}", "--no-seed", "--force")

        self.assertIn("--clear", str(ctx.exception))


@tag("slow", "seed")
class SeedDemoDataClearTest(_SeedDemoDataBase):
    def test_clear_removes_demo_data(self) -> None:
        """Verify that --clear removes demo data."""
        out1 = StringIO()
        out2 = StringIO()

        # First seed
        call_command("seed_demo_data", f"--tenant-id={self.tenant.pk}", "--force", stdout=out1)
        self.assertEqual(Product.objects.count(), EXPECTED_PRODUCTS)

        # Clear only
        call_command(
            "seed_demo_data",
            f"--tenant-id={self.tenant.pk}",
            "--clear",
            "--no-seed",
            "--force",
            stdout=out2,
        )
        self.assertEqual(Product.objects.count(), 0)
        self.assertEqual(PickupLocation.objects.count(), 0)
        self.assertEqual(Customer.objects.count(), 0)
        self.assertIn("Demo data cleared!", out2.getvalue())


@tag("slow", "seed")
class SeedDemoDataClearReseedTest(_SeedDemoDataBase):
    def test_clear_and_reseed(self) -> None:
        """Verify that --clear followed by seeding works correctly."""
        out = StringIO()

        # Seed first
        call_command(
            "seed_demo_data", f"--tenant-id={self.tenant.pk}", "--force", stdout=StringIO()
        )

        # Clear and reseed
        call_command(
            "seed_demo_data", f"--tenant-id={self.tenant.pk}", "--clear", "--force", stdout=out
        )

        # Should have same counts as fresh seed
        self.assertEqual(Product.objects.count(), EXPECTED_PRODUCTS)
        self.assertEqual(PickupLocation.objects.count(), EXPECTED_LOCATIONS)
        self.assertIn("Demo data cleared!", out.getvalue())
        self.assertIn("Demo data seeded successfully!", out.getvalue())
