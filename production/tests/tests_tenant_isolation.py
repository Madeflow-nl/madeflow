"""Tests for tenant isolation in production services and views."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from customers.models import Customer
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from production.dataclasses import ProductData
from production.models import StockProduction
from production.services import (
    get_combined_overview,
    get_order_quantities,
    get_production_context,
    get_stock_quantities,
)
from products.models import PriceCategory, Product, ProductPrice, VatCategory


class TenantIsolationTestCase(TestCase):
    """Base setup with two tenants, each with their own products, customers, orders."""

    def setUp(self) -> None:
        # ── Tenant A (Bakkerij Sanne) ──
        self.tenant_a = Tenant.objects.create(
            name="Bakkerij Sanne",
            slug="sanne",
            domain="",
            production_lead_days=0,
        )
        self.vat_a = VatCategory.objects.create(
            tenant=self.tenant_a, name="BTW Hoog", slug="hoog", rate=Decimal("0.2100")
        )
        self.price_cat_a = PriceCategory.objects.create(
            tenant=self.tenant_a, name="Retail", slug="retail", display_incl_vat=True
        )
        self.product_a = Product.objects.create(
            tenant=self.tenant_a,
            name="Desembrood A",
            sku="DSM-A",
            is_active=True,
            vat_category=self.vat_a,
        )
        self.customer_a = Customer.objects.create(
            tenant=self.tenant_a, name="Klant A", email="a@test.nl"
        )
        # ProductPrice must match the category that Customer.save() auto-assigns
        ProductPrice.objects.create(
            product=self.product_a,
            category=self.customer_a.price_category,
            price=Decimal("6.50"),
        )
        self.location_a = PickupLocation.objects.create(
            tenant=self.tenant_a, name="Winkel A", type="shop", is_active=True
        )

        # ── Tenant B (Koekenhuis) ──
        self.tenant_b = Tenant.objects.create(
            name="Koekenhuis",
            slug="koekenhuis",
            domain="",
            production_lead_days=0,
        )
        self.vat_b = VatCategory.objects.create(
            tenant=self.tenant_b, name="BTW Hoog", slug="hoog", rate=Decimal("0.2100")
        )
        self.price_cat_b = PriceCategory.objects.create(
            tenant=self.tenant_b, name="Retail", slug="retail", display_incl_vat=True
        )
        self.product_b = Product.objects.create(
            tenant=self.tenant_b,
            name="Desembrood B",
            sku="DSM-B",
            is_active=True,
            vat_category=self.vat_b,
        )
        self.customer_b = Customer.objects.create(
            tenant=self.tenant_b, name="Klant B", email="b@test.nl"
        )
        ProductPrice.objects.create(
            product=self.product_b,
            category=self.customer_b.price_category,
            price=Decimal("6.50"),
        )
        self.location_b = PickupLocation.objects.create(
            tenant=self.tenant_b, name="Winkel B", type="shop", is_active=True
        )

        self.test_date = date(2026, 4, 1)

        # ── Orders for both tenants ──
        create_order(
            customer=self.customer_a,
            lines=[OrderLineInput(product_id=self.product_a.id, quantity=10)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=self.test_date,
            pickup_location=self.location_a,
            tenant=self.tenant_a,
        )
        create_order(
            customer=self.customer_b,
            lines=[OrderLineInput(product_id=self.product_b.id, quantity=20)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=self.test_date,
            pickup_location=self.location_b,
            tenant=self.tenant_b,
        )

        # ── Stock productions for both tenants ──
        StockProduction.objects.create(
            tenant=self.tenant_a,
            product=self.product_a,
            production_date=self.test_date,
            quantity=5,
        )
        StockProduction.objects.create(
            tenant=self.tenant_b,
            product=self.product_b,
            production_date=self.test_date,
            quantity=15,
        )


class GetOrderQuantitiesTenantIsolationTests(TenantIsolationTestCase):
    """get_order_quantities must only return orders for the given tenant."""

    def test_tenant_a_sees_only_own_orders(self) -> None:
        rows = get_order_quantities(self.tenant_a, self.test_date)
        product_ids = {r["product_id"] for r in rows}
        self.assertIn(self.product_a.id, product_ids)
        self.assertNotIn(self.product_b.id, product_ids)

    def test_tenant_b_sees_only_own_orders(self) -> None:
        rows = get_order_quantities(self.tenant_b, self.test_date)
        product_ids = {r["product_id"] for r in rows}
        self.assertIn(self.product_b.id, product_ids)
        self.assertNotIn(self.product_a.id, product_ids)

    def test_tenant_a_correct_quantity(self) -> None:
        rows = get_order_quantities(self.tenant_a, self.test_date)
        qty_map = {r["product_id"]: r["order_qty"] for r in rows}
        self.assertEqual(qty_map[self.product_a.id], 10)

    def test_tenant_b_correct_quantity(self) -> None:
        rows = get_order_quantities(self.tenant_b, self.test_date)
        qty_map = {r["product_id"]: r["order_qty"] for r in rows}
        self.assertEqual(qty_map[self.product_b.id], 20)


class GetStockQuantitiesTenantIsolationTests(TenantIsolationTestCase):
    """get_stock_quantities must only return stock for the given tenant."""

    def test_tenant_a_sees_only_own_stock(self) -> None:
        rows = get_stock_quantities(self.tenant_a, self.test_date)
        product_ids = {r["product_id"] for r in rows}
        self.assertIn(self.product_a.id, product_ids)
        self.assertNotIn(self.product_b.id, product_ids)

    def test_tenant_b_sees_only_own_stock(self) -> None:
        rows = get_stock_quantities(self.tenant_b, self.test_date)
        product_ids = {r["product_id"] for r in rows}
        self.assertIn(self.product_b.id, product_ids)
        self.assertNotIn(self.product_a.id, product_ids)


class GetCombinedOverviewTenantIsolationTests(TenantIsolationTestCase):
    """get_combined_overview must only return data for the given tenant."""

    def test_tenant_a_combined_isolation(self) -> None:
        rows = get_combined_overview(self.tenant_a, self.test_date)
        product_ids = {r["product_id"] for r in rows}
        self.assertIn(self.product_a.id, product_ids)
        self.assertNotIn(self.product_b.id, product_ids)

    def test_tenant_b_combined_isolation(self) -> None:
        rows = get_combined_overview(self.tenant_b, self.test_date)
        product_ids = {r["product_id"] for r in rows}
        self.assertIn(self.product_b.id, product_ids)
        self.assertNotIn(self.product_a.id, product_ids)

    def test_tenant_a_combined_quantities(self) -> None:
        rows = get_combined_overview(self.tenant_a, self.test_date)
        row = next(r for r in rows if r["product_id"] == self.product_a.id)
        self.assertEqual(row["order_qty"], 10)
        self.assertEqual(row["stock_qty"], 5)
        self.assertEqual(row["total_qty"], 15)


class GetProductionContextTenantIsolationTests(TenantIsolationTestCase):
    """get_production_context must only include products and orders for the given tenant."""

    def _get_all_product_ids(self, tenant: Tenant) -> set[int]:
        ctx = get_production_context(tenant, self.test_date, self.test_date)
        ids: set[int] = set()
        for cat in ctx.categories:
            for p in cat.products:
                ids.add(p.product_id)
        return ids

    def _get_product_data(self, tenant: Tenant, product_id: int) -> ProductData | None:
        ctx = get_production_context(tenant, self.test_date, self.test_date)
        for cat in ctx.categories:
            for p in cat.products:
                if p.product_id == product_id:
                    return p
        return None

    def test_tenant_a_only_sees_own_products(self) -> None:
        product_ids = self._get_all_product_ids(self.tenant_a)
        self.assertIn(self.product_a.id, product_ids)
        self.assertNotIn(self.product_b.id, product_ids)

    def test_tenant_b_only_sees_own_products(self) -> None:
        product_ids = self._get_all_product_ids(self.tenant_b)
        self.assertIn(self.product_b.id, product_ids)
        self.assertNotIn(self.product_a.id, product_ids)

    def test_tenant_a_order_quantities_correct(self) -> None:
        p = self._get_product_data(self.tenant_a, self.product_a.id)
        assert p is not None
        self.assertEqual(p.per_day[self.test_date].order_qty, 10)

    def test_tenant_b_order_quantities_correct(self) -> None:
        p = self._get_product_data(self.tenant_b, self.product_b.id)
        assert p is not None
        self.assertEqual(p.per_day[self.test_date].order_qty, 20)

    def test_tenant_a_stock_quantities_correct(self) -> None:
        p = self._get_product_data(self.tenant_a, self.product_a.id)
        assert p is not None
        self.assertEqual(p.per_day[self.test_date].stock_qty, 5)

    def test_tenant_a_no_cross_tenant_order_leakage(self) -> None:
        """Tenant A must not see tenant B's order quantity of 20."""
        ctx = get_production_context(self.tenant_a, self.test_date, self.test_date)
        for cat in ctx.categories:
            for p in cat.products:
                dq = p.per_day[self.test_date]
                self.assertNotEqual(
                    dq.order_qty,
                    20,
                    f"Product {p.product_name} shows tenant B's order qty",
                )

    def test_grand_total_excludes_other_tenant(self) -> None:
        ctx = get_production_context(self.tenant_a, self.test_date, self.test_date)
        # Tenant A has order=10 + stock=5 = 15
        self.assertEqual(ctx.grand_total.order, 10)
        self.assertEqual(ctx.grand_total.stock, 5)
        self.assertEqual(ctx.grand_total.total, 15)
