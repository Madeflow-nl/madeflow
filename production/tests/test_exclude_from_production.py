"""Tests for exclude_from_production and is_shipping_fee filtering in production."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from production.models import StockProduction
from production.services import (
    get_combined_overview,
    get_order_quantities,
    get_production_context,
    get_stock_quantities,
)
from products.models import PriceCategory, Product, ProductPrice, VatCategory


class ExcludeFromProductionServiceTests(TestCase):
    """Tests that excluded products are filtered from production services."""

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
        self.normal_product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DSM001",
            is_active=True,
            vat_category=self.vat,
        )
        self.excluded_product = Product.objects.create(
            tenant=self.tenant,
            name="Verpakkingsmateriaal",
            sku="VPK001",
            is_active=True,
            exclude_from_production=True,
            vat_category=self.vat,
        )
        self.shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHP001",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat,
        )
        for product in [self.normal_product, self.excluded_product, self.shipping_product]:
            ProductPrice.objects.get_or_create(
                product=product,
                category=self.price_cat,
                defaults={"price": Decimal("5.00")},
            )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test", email="exclude@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.test_date = date(2026, 4, 1)
        self.tenant.production_lead_days = 0
        self.tenant.save()

    def _create_order(self, products_qty: list[tuple[Any, ...]]) -> None:
        """Helper: create an order with given product/qty pairs."""
        lines = [OrderLineInput(product_id=p.id, quantity=q) for p, q in products_qty]
        create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=self.test_date,
            pickup_location=self.location,
            tenant=self.tenant,
        )

    # ── get_order_quantities ─────────────────────────────────

    def test_normal_product_in_order_quantities(self) -> None:
        """Normal products appear in order quantities."""
        self._create_order([(self.normal_product, 5)])
        rows = get_order_quantities(self.tenant, self.test_date)
        names = [r["product_name"] for r in rows]
        self.assertIn("Desembrood", names)

    def test_excluded_product_not_in_order_quantities(self) -> None:
        """Products with exclude_from_production=True are filtered out."""
        self._create_order([(self.excluded_product, 3)])
        rows = get_order_quantities(self.tenant, self.test_date)
        names = [r["product_name"] for r in rows]
        self.assertNotIn("Verpakkingsmateriaal", names)

    def test_shipping_product_not_in_order_quantities(self) -> None:
        """Products with is_shipping_fee=True are filtered out."""
        self._create_order([(self.shipping_product, 1)])
        rows = get_order_quantities(self.tenant, self.test_date)
        names = [r["product_name"] for r in rows]
        self.assertNotIn("Verzendkosten", names)

    # ── get_stock_quantities ─────────────────────────────────

    def test_excluded_product_not_in_stock_quantities(self) -> None:
        """Stock for excluded products is filtered out."""
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.excluded_product,
            production_date=self.test_date,
            quantity=10,
        )
        rows = get_stock_quantities(self.tenant, self.test_date)
        names = [r["product_name"] for r in rows]
        self.assertNotIn("Verpakkingsmateriaal", names)

    def test_shipping_product_not_in_stock_quantities(self) -> None:
        """Stock for shipping fee products is filtered out."""
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.shipping_product,
            production_date=self.test_date,
            quantity=10,
        )
        rows = get_stock_quantities(self.tenant, self.test_date)
        names = [r["product_name"] for r in rows]
        self.assertNotIn("Verzendkosten", names)

    # ── get_combined_overview ────────────────────────────────

    def test_excluded_product_not_in_combined_overview(self) -> None:
        """Excluded products filtered from combined overview even with orders + stock."""
        self._create_order([(self.excluded_product, 5)])
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.excluded_product,
            production_date=self.test_date,
            quantity=10,
        )
        rows = get_combined_overview(self.tenant, self.test_date)
        names = [r["product_name"] for r in rows]
        self.assertNotIn("Verpakkingsmateriaal", names)

    # ── get_production_context ───────────────────────────────

    def test_normal_product_in_production_context(self) -> None:
        """Normal products appear in production context."""
        self._create_order([(self.normal_product, 5)])
        ctx = get_production_context(self.tenant, self.test_date, self.test_date)
        product_names = [p.product_name for cat in ctx.categories for p in cat.products]
        self.assertIn("Desembrood", product_names)

    def test_excluded_product_not_in_production_context(self) -> None:
        """Products with exclude_from_production=True are not in production context."""
        self._create_order([(self.normal_product, 5), (self.excluded_product, 3)])
        ctx = get_production_context(self.tenant, self.test_date, self.test_date)
        product_names = [p.product_name for cat in ctx.categories for p in cat.products]
        self.assertNotIn("Verpakkingsmateriaal", product_names)

    def test_shipping_product_not_in_production_context(self) -> None:
        """Products with is_shipping_fee=True are not in production context."""
        self._create_order([(self.normal_product, 5), (self.shipping_product, 1)])
        ctx = get_production_context(self.tenant, self.test_date, self.test_date)
        product_names = [p.product_name for cat in ctx.categories for p in cat.products]
        self.assertNotIn("Verzendkosten", product_names)

    def test_excluded_product_stock_not_in_production_context(self) -> None:
        """Stock for excluded products does not appear in production context."""
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.excluded_product,
            production_date=self.test_date,
            quantity=10,
        )
        ctx = get_production_context(self.tenant, self.test_date, self.test_date)
        product_names = [p.product_name for cat in ctx.categories for p in cat.products]
        self.assertNotIn("Verpakkingsmateriaal", product_names)


class ExcludeFromProductionSearchPanelTests(TestCase):
    """Tests that excluded products are filtered from the matrix search panel."""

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
        self.normal_product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DSM001",
            is_active=True,
            vat_category=self.vat,
        )
        self.excluded_product = Product.objects.create(
            tenant=self.tenant,
            name="Verpakkingsmateriaal",
            sku="VPK001",
            is_active=True,
            exclude_from_production=True,
            vat_category=self.vat,
        )
        self.shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHP001",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat,
        )

    def test_excluded_product_not_in_search_panel(self) -> None:
        """Products with exclude_from_production=True are not in the search panel."""
        resp = self.client.get("/production/?period=today")
        self.assertEqual(resp.status_code, 200)
        product_names = [name for _id, name in resp.context["all_active_products"]]
        self.assertNotIn("Verpakkingsmateriaal", product_names)

    def test_shipping_product_not_in_search_panel(self) -> None:
        """Products with is_shipping_fee=True are not in the search panel."""
        resp = self.client.get("/production/?period=today")
        self.assertEqual(resp.status_code, 200)
        product_names = [name for _id, name in resp.context["all_active_products"]]
        self.assertNotIn("Verzendkosten", product_names)

    def test_normal_product_not_in_search_panel_because_in_matrix(self) -> None:
        """Normal active products are already in the matrix, so not in search panel."""
        resp = self.client.get("/production/?period=today")
        self.assertEqual(resp.status_code, 200)
        product_names = [name for _id, name in resp.context["all_active_products"]]
        # Normal product is in the matrix, so correctly absent from search panel
        self.assertNotIn("Desembrood", product_names)
