"""Production tests."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from io import StringIO
from typing import Any

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import IntegrityError
from django.test import Client, TestCase

from core.constants import ORDER_STATUS_COMPLETED
from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from production.models import StockProduction
from production.services import (
    get_combined_overview,
    get_order_quantities,
    get_production_context,
    get_stock_quantities,
)
from products.models import PriceCategory, Product, ProductPrice, VatCategory


def _precreate_seed_objects() -> None:
    """Pre-create tenant-scoped objects so seed_production_data's get_or_create finds them."""
    tenant = Tenant.load()
    vat, _ = VatCategory.objects.get_or_create(
        tenant=tenant, slug="hoog", defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")}
    )
    PriceCategory.objects.get_or_create(
        tenant=tenant,
        slug="retail",
        defaults={"name": "Retail", "display_incl_vat": True},
    )
    PickupLocation.objects.get_or_create(
        tenant=tenant,
        name="Winkel",
        defaults={"type": "shop", "is_active": True},
    )
    Customer.objects.get_or_create(
        tenant=tenant,
        email="test@bakkerij.nl",
        defaults={"name": "Test Klant"},
    )
    for name, sku in [
        ("Desembrood", "DSM001"),
        ("Croissant", "CRO001"),
        ("Speculaas", "SPC001"),
        ("Boerenbrood", "BOE001"),
        ("Kaneelbroodje", "KAN001"),
    ]:
        Product.objects.get_or_create(
            tenant=tenant,
            sku=sku,
            defaults={"name": name, "is_active": True, "vat_category": vat},
        )


class SeedProductionDataTests(TestCase):
    """Tests for seed_production_data management command."""

    def setUp(self) -> None:
        _precreate_seed_objects()

    def test_seed_creates_orders(self) -> None:
        """Command creates orders without errors."""
        out = StringIO()
        call_command("seed_production_data", stdout=out)
        self.assertGreater(Order.objects.count(), 0)

    def test_seed_is_idempotent(self) -> None:
        """Running twice does not crash (products/customers get_or_create)."""
        out = StringIO()
        call_command("seed_production_data", stdout=out)
        count_first = Order.objects.count()
        call_command("seed_production_data", stdout=out)
        count_second = Order.objects.count()
        # Second run creates more orders (that's fine), but doesn't crash
        self.assertGreater(count_second, count_first)


class StockProductionModelTests(TestCase):
    """Tests for StockProduction model."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.vat, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="hoog", defaults={"name": "Hoog", "rate": Decimal("0.2100")}
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DSM001",
            is_active=True,
            vat_category=self.vat,
        )

    def test_create_stock_production(self) -> None:
        """Can create a StockProduction record."""
        sp = StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=date(2026, 3, 15),
            quantity=10,
        )
        self.assertEqual(sp.quantity, 10)
        self.assertEqual(sp.note, "")

    def test_create_with_note(self) -> None:
        """Can create with optional note."""
        sp = StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=date(2026, 3, 15),
            quantity=5,
            note="Extra voor markt",
        )
        self.assertEqual(sp.note, "Extra voor markt")

    def test_unique_constraint(self) -> None:
        """Cannot create two StockProduction for same tenant+product+date."""
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=date(2026, 3, 15),
            quantity=10,
        )
        with self.assertRaises(IntegrityError):
            StockProduction.objects.create(
                tenant=self.tenant,
                product=self.product,
                production_date=date(2026, 3, 15),
                quantity=5,
            )

    def test_different_dates_allowed(self) -> None:
        """Same product on different dates is allowed."""
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=date(2026, 3, 15),
            quantity=10,
        )
        sp2 = StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=date(2026, 3, 16),
            quantity=5,
        )
        self.assertEqual(sp2.quantity, 5)

    def test_str(self) -> None:
        """String representation is readable."""
        sp = StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=date(2026, 3, 15),
            quantity=10,
        )
        self.assertIn("Desembrood", str(sp))
        self.assertIn("10", str(sp))


class ProductionServiceTests(TestCase):
    """Tests for production service functions."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")},
        )[0]
        self.price_cat = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )[0]
        self.product_a = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DSM001",
            is_active=True,
            vat_category=self.vat,
        )
        self.product_b = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CRO001",
            is_active=True,
            vat_category=self.vat,
        )
        ProductPrice.objects.get_or_create(
            product=self.product_a, category=self.price_cat, defaults={"price": Decimal("6.50")}
        )
        ProductPrice.objects.get_or_create(
            product=self.product_b, category=self.price_cat, defaults={"price": Decimal("2.50")}
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test", email="test@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.test_date = date(2026, 3, 15)

        # Ensure production_lead_days is 0 so production_date == pickup_date
        self.tenant.production_lead_days = 0
        self.tenant.save()

    def _create_order_with_lines(self, products_qty: list[tuple[Any, ...]]) -> Order:
        """Helper: create an order with given product/qty pairs."""
        lines = [OrderLineInput(product_id=p.id, quantity=q) for p, q in products_qty]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=self.test_date,
            pickup_location=self.location,
            tenant=self.tenant,
        )
        return order

    def test_variant_inherits_parent_category(self) -> None:
        """Een variant zonder eigen categorie staat in de parent-categorie, niet in 'Overig'."""
        from products.models import ProductCategory

        cat = ProductCategory.objects.create(tenant=self.tenant, name="Brood", display_order=1)
        self.product_a.categories.set([cat])
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood 800g",
            sku="DSM001-800",
            is_active=True,
            vat_category=self.vat,
            parent=self.product_a,
            variant_name="800g",
        )

        ctx = get_production_context(self.tenant, self.test_date, self.test_date)
        cat_by_name = {c.name: c for c in ctx.categories}
        self.assertIn("Brood", cat_by_name)
        brood_products = {p.product_id: p for p in cat_by_name["Brood"].products}
        self.assertIn(variant.id, brood_products)
        # Variant-rij toont "hoofdproduct variantnaam" (eenduidig in de dagkaart).
        self.assertEqual(brood_products[variant.id].product_name, "Desembrood 800g")
        self.assertTrue(brood_products[variant.id].is_variant)
        overig = cat_by_name.get("Overig")
        if overig is not None:
            self.assertNotIn(variant.id, [p.product_id for p in overig.products])

    def test_get_order_quantities_basic(self) -> None:
        """Returns correct quantities from orders."""
        self._create_order_with_lines([(self.product_a, 3), (self.product_b, 5)])
        rows = get_order_quantities(self.tenant, self.test_date)
        qty_by_name = {r["product_name"]: r["order_qty"] for r in rows}
        self.assertEqual(qty_by_name["Desembrood"], 3)
        self.assertEqual(qty_by_name["Croissant"], 5)

    def test_get_order_quantities_aggregates_multiple_orders(self) -> None:
        """Sums quantities across multiple orders."""
        self._create_order_with_lines([(self.product_a, 3)])
        self._create_order_with_lines([(self.product_a, 7)])
        rows = get_order_quantities(self.tenant, self.test_date)
        qty_by_name = {r["product_name"]: r["order_qty"] for r in rows}
        self.assertEqual(qty_by_name["Desembrood"], 10)

    def test_get_order_quantities_empty(self) -> None:
        """Returns empty list when no orders exist for date."""
        rows = get_order_quantities(self.tenant, self.test_date)
        self.assertEqual(rows, [])

    def test_get_stock_quantities(self) -> None:
        """Returns correct stock quantities."""
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product_a,
            production_date=self.test_date,
            quantity=20,
            note="Extra voor markt",
        )
        rows = get_stock_quantities(self.tenant, self.test_date)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["stock_qty"], 20)
        self.assertEqual(rows[0]["note"], "Extra voor markt")

    def test_get_combined_overview(self) -> None:
        """Combines orders and stock into one overview."""
        self._create_order_with_lines([(self.product_a, 10)])
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product_a,
            production_date=self.test_date,
            quantity=5,
        )
        rows = get_combined_overview(self.tenant, self.test_date)
        desem = next(r for r in rows if r["product_name"] == "Desembrood")
        self.assertEqual(desem["order_qty"], 10)
        self.assertEqual(desem["stock_qty"], 5)
        self.assertEqual(desem["total_qty"], 15)

    def test_combined_overview_stock_only_product(self) -> None:
        """Products with only stock (no orders) appear in overview."""
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product_b,
            production_date=self.test_date,
            quantity=30,
        )
        rows = get_combined_overview(self.tenant, self.test_date)
        croissant = next(r for r in rows if r["product_name"] == "Croissant")
        self.assertEqual(croissant["order_qty"], 0)
        self.assertEqual(croissant["stock_qty"], 30)
        self.assertEqual(croissant["total_qty"], 30)

    def test_combined_overview_recipe_data_is_none(self) -> None:
        """recipe_data hook is None for now (filled after ronde 5)."""
        self._create_order_with_lines([(self.product_a, 1)])
        rows = get_combined_overview(self.tenant, self.test_date)
        for row in rows:
            self.assertIsNone(row["recipe_data"])

    def test_combined_overview_empty(self) -> None:
        """Empty date returns empty list."""
        rows = get_combined_overview(self.tenant, self.test_date)
        self.assertEqual(rows, [])

    def test_completed_order_blijft_in_productie_overzicht(self) -> None:
        """Een voltooide bestelling verdwijnt NIET uit het productie-overzicht.

        Productie wordt live afgeleid uit orders; zonder completed zou de bakker
        niet meer zien wat er gemaakt is zodra een bestelling voltooid wordt.
        """
        order = self._create_order_with_lines([(self.product_a, 4)])
        Order.objects.filter(pk=order.pk).update(status=ORDER_STATUS_COMPLETED)

        # get_order_quantities (baklijst-bron) telt de voltooide order mee
        qty_by_name = {
            r["product_name"]: r["order_qty"]
            for r in get_order_quantities(self.tenant, self.test_date)
        }
        self.assertEqual(qty_by_name["Desembrood"], 4)

        # en de multi-day context (matrix / PDF's / dag-API) ook
        ctx = get_production_context(self.tenant, self.test_date, self.test_date)
        product_names = [p.product_name for cat in ctx.categories for p in cat.products]
        self.assertIn("Desembrood", product_names)


class SaveStockProductionViewTests(TestCase):
    """Tests for the save_stock_production AJAX endpoint."""

    def setUp(self) -> None:
        self.client = Client()
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.tenant = Tenant.load()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")},
        )[0]
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DSM001",
            is_active=True,
            vat_category=self.vat,
        )

    def test_save_creates_stock(self) -> None:
        """POST creates a StockProduction record."""
        resp = self.client.post(
            "/production/stock/save/",
            data=json.dumps(
                {
                    "product_id": self.product.id,
                    "production_date": "2026-03-15",
                    "quantity": 10,
                    "note": "Extra",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertTrue(data["created"])
        self.assertEqual(StockProduction.objects.count(), 1)

    def test_save_zero_deletes(self) -> None:
        """POST with quantity=0 deletes existing record."""
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=date(2026, 3, 15),
            quantity=10,
        )
        resp = self.client.post(
            "/production/stock/save/",
            data=json.dumps(
                {
                    "product_id": self.product.id,
                    "production_date": "2026-03-15",
                    "quantity": 0,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["deleted"])
        self.assertEqual(StockProduction.objects.count(), 0)

    def test_save_requires_login(self) -> None:
        """Anonymous users are redirected."""
        self.client.logout()
        resp = self.client.post(
            "/production/stock/save/",
            data=json.dumps(
                {
                    "product_id": self.product.id,
                    "production_date": "2026-03-15",
                    "quantity": 5,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 302)


class ProducTielijstPdfTests(TestCase):
    """Tests for productielijst PDF view."""

    def setUp(self) -> None:
        _precreate_seed_objects()
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="baker", password="test123")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="baker", password="test123")

    def test_productielijst_empty(self) -> None:
        """Productielijst PDF returns 200 with empty data."""
        response = self.client.get(
            "/production/productielijst/pdf/?period=custom&start_date=2030-01-01&end_date=2030-01-01"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

    def test_productielijst_with_data(self) -> None:
        """Productielijst PDF generates with seeded data."""
        out = StringIO()
        call_command("seed_production_data", stdout=out)

        response = self.client.get("/production/productielijst/pdf/?period=tomorrow")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertGreater(len(response.content), 100)


class BestellingenoverzichtPdfTests(TestCase):
    """Tests for bestellingenoverzicht PDF view."""

    def setUp(self) -> None:
        _precreate_seed_objects()
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="baker", password="test123")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="baker", password="test123")

    def test_bestellingenoverzicht_empty(self) -> None:
        """Bestellingenoverzicht PDF returns 200 with empty data."""
        response = self.client.get(
            "/production/bestellingenoverzicht/pdf/"
            "?period=custom&start_date=2030-01-01&end_date=2030-01-01"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

    def test_bestellingenoverzicht_with_data(self) -> None:
        """Bestellingenoverzicht PDF generates with seeded data."""
        out = StringIO()
        call_command("seed_production_data", stdout=out)

        response = self.client.get("/production/bestellingenoverzicht/pdf/?period=tomorrow")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertGreater(len(response.content), 100)
