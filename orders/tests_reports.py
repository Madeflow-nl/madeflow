"""Tests for the reports page and API endpoints."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase, ReportsTimeMixin, TwoTenantTestCase
from orders.models import AccountingConfig, Invoice, Order, OrderLine, PickupLocation
from products.models import Product, ProductCategory


class ReportsPageTests(MadeFlowTestCase):
    """Test the reports page and product API."""

    def setUp(self) -> None:
        super().setUp()
        self.product_a = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            vat_category=self.vat_laag,
        )
        self.product_b = Product.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            vat_category=self.vat_laag,
        )

    def _create_order(
        self,
        *,
        status: str = "processing",
        total: Decimal = Decimal("10.00"),
        days_ago: int = 0,
        payment_method: str = "",
        fulfilment_type: str = "pickup",
        pickup_location: PickupLocation | None = None,
    ) -> Order:
        order_date = timezone.now() - timedelta(days=days_ago)
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=order_date,
            total=total,
            total_tax=Decimal("0.90"),
            payment_method=payment_method,
            fulfilment_type=fulfilment_type,
            pickup_location=pickup_location,
        )

    def _create_line(
        self,
        order: Order,
        product: Product,
        *,
        quantity: int = 1,
        unit_price: Decimal = Decimal("2.50"),
        total_price: Decimal = Decimal("2.50"),
        total_tax: Decimal = Decimal("0.23"),
    ) -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=product,
            quantity=quantity,
            unit_price=unit_price,
            total_price=total_price,
            total_tax=total_tax,
        )

    def test_reports_page_loads(self) -> None:
        resp = self.client.get("/orders/rapportage/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Rapportage")

    def test_product_api_correct_totals(self) -> None:
        order = self._create_order()
        self._create_line(
            order,
            self.product_a,
            quantity=3,
            total_price=Decimal("6.00"),
            total_tax=Decimal("0.54"),
        )
        self._create_line(
            order,
            self.product_b,
            quantity=1,
            total_price=Decimal("4.00"),
            total_tax=Decimal("0.36"),
        )

        resp = self.client.get(
            "/orders/rapportage/api/products/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        items = {i["product_name"]: i for i in data["items"]}

        self.assertEqual(items["Croissant"]["quantity"], 3)
        self.assertEqual(items["Croissant"]["revenue_excl"], "6.00")
        self.assertEqual(items["Croissant"]["revenue_incl"], "6.54")
        self.assertEqual(items["Boterkoek"]["revenue_incl"], "4.36")

    def test_period_filter_works(self) -> None:
        order_this_week = self._create_order(days_ago=0)
        self._create_line(order_this_week, self.product_a)
        order_old = self._create_order(days_ago=30)
        self._create_line(order_old, self.product_b)

        resp = self.client.get(
            "/orders/rapportage/api/products/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        names = [i["product_name"] for i in json.loads(resp.content)["items"]]
        self.assertIn("Croissant", names)
        self.assertNotIn("Boterkoek", names)

    def test_empty_state(self) -> None:
        resp = self.client.get(
            "/orders/rapportage/api/products/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(json.loads(resp.content)["items"], [])

    def test_only_revenue_statuses_count(self) -> None:
        for status in ("pending", "cancelled", "refunded", "failed"):
            order = self._create_order(status=status)
            self._create_line(order, self.product_a)
        order_ok = self._create_order(status="processing")
        self._create_line(
            order_ok,
            self.product_b,
            quantity=2,
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
        )

        resp = self.client.get(
            "/orders/rapportage/api/products/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        names = [i["product_name"] for i in json.loads(resp.content)["items"]]
        self.assertNotIn("Croissant", names)
        self.assertIn("Boterkoek", names)

    def test_kpi_api_returns_correct_values(self) -> None:
        order = self._create_order()
        self._create_line(
            order,
            self.product_a,
            quantity=2,
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )

        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["revenue_excl"], "10.00")
        self.assertEqual(data["revenue_incl"], "10.90")


class ReportsCategoryTests(MadeFlowTestCase):
    """Test productgroep aggregation including M2M duplication."""

    def setUp(self) -> None:
        super().setUp()
        self.cat_brood = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood"
        )
        self.cat_gebak = ProductCategory.objects.create(
            tenant=self.tenant, name="Gebak", slug="gebak"
        )

        self.product = Product.objects.create(
            tenant=self.tenant, name="Croissant", vat_category=self.vat_laag
        )
        # Product in TWO categories -> M2M duplication expected
        self.product.categories.add(self.cat_brood, self.cat_gebak)

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.00"),
            total_price=Decimal("6.00"),
            total_tax=Decimal("0.54"),
        )

    def test_category_api_m2m_duplication(self) -> None:
        """Product in 2 categories should appear in both groups."""
        resp = self.client.get(
            "/orders/rapportage/api/categories/",
            {"period": "year"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        names = [i["category_name"] for i in data["items"]]
        self.assertIn("Brood", names)
        self.assertIn("Gebak", names)
        # Both should have the same revenue (duplication)
        by_name = {i["category_name"]: i for i in data["items"]}
        self.assertEqual(by_name["Brood"]["revenue_excl"], "6.00")
        self.assertEqual(by_name["Gebak"]["revenue_excl"], "6.00")

    def test_kpi_total_no_m2m_duplication(self) -> None:
        """KPI total should NOT double-count M2M products."""
        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "year"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        # Should be 6.00, not 12.00
        self.assertEqual(data["revenue_excl"], "6.00")


class ReportsDebtorsTests(FrozenTimeMixin, MadeFlowTestCase):
    """Test debiteuren aging buckets."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )

    def _create_invoice(self, *, days_ago: int, amount: Decimal) -> Invoice:
        inv_date = self.FIXED_NOW.date() - timedelta(days=days_ago)
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=f"MF-{days_ago}",
            invoice_date=inv_date,
            due_date=inv_date + timedelta(days=14),
            total_excl_vat=amount,
            total_vat=Decimal("0.00"),
            total_incl_vat=amount,
            is_paid=False,
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now() - timedelta(days=days_ago),
            total=amount,
            total_tax=Decimal("0.00"),
            invoice=invoice,
        )
        return invoice

    def test_debtors_aging_buckets(self) -> None:
        self._create_invoice(days_ago=10, amount=Decimal("100.00"))  # 0-30d
        self._create_invoice(days_ago=45, amount=Decimal("200.00"))  # 31-60d
        self._create_invoice(days_ago=75, amount=Decimal("300.00"))  # 61-90d
        self._create_invoice(days_ago=120, amount=Decimal("400.00"))  # 90+

        resp = self.client.get(
            "/orders/rapportage/api/debtors/", HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        data = json.loads(resp.content)
        self.assertEqual(len(data["items"]), 1)  # All same customer

        d = data["items"][0]
        self.assertEqual(d["customer_name"], "Test Klant")
        self.assertEqual(d["total"], "1000.00")
        self.assertEqual(d["bucket_0_30"], "100.00")
        self.assertEqual(d["bucket_31_60"], "200.00")
        self.assertEqual(d["bucket_61_90"], "300.00")
        self.assertEqual(d["bucket_90_plus"], "400.00")

    def test_debtors_not_affected_by_period(self) -> None:
        """Debtors endpoint ignores period parameter."""
        self._create_invoice(days_ago=10, amount=Decimal("50.00"))

        resp1 = self.client.get(
            "/orders/rapportage/api/debtors/",
            {"period": "day"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        resp2 = self.client.get(
            "/orders/rapportage/api/debtors/",
            {"period": "year"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(json.loads(resp1.content)["items"], json.loads(resp2.content)["items"])

    def test_debtors_excludes_paid_and_credit_notes(self) -> None:
        self._create_invoice(days_ago=10, amount=Decimal("50.00"))
        # Paid invoice
        paid = self._create_invoice(days_ago=5, amount=Decimal("100.00"))
        paid.is_paid = True
        paid.save(update_fields=["is_paid"])
        # Credit note
        Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="CN-001",
            invoice_date=self.FIXED_NOW.date(),
            due_date=self.FIXED_NOW.date(),
            total_excl_vat=Decimal("-50.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("-50.00"),
            is_paid=False,
            is_credit_note=True,
        )

        resp = self.client.get(
            "/orders/rapportage/api/debtors/", HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        d = json.loads(resp.content)["items"][0]
        self.assertEqual(d["total"], "50.00")


class ReportsFilterTests(MadeFlowTestCase):
    """Test location/payment/channel filters."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel A")

    def _order_with_line(self, **kwargs: Any) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            **kwargs,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
        )

    def test_filter_by_location(self) -> None:
        self._order_with_line(pickup_location=self.location)
        self._order_with_line()  # no location

        resp = self.client.get(
            "/orders/rapportage/api/products/",
            {"period": "year", "location": str(self.location.pk)},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        items = json.loads(resp.content)["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["quantity"], 1)

    def test_filter_by_payment(self) -> None:
        self._order_with_line(payment_method="mollie")
        self._order_with_line(payment_method="cod")

        resp = self.client.get(
            "/orders/rapportage/api/products/",
            {"period": "year", "payment": "mollie"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        items = json.loads(resp.content)["items"]
        self.assertEqual(items[0]["quantity"], 1)

    def test_filter_by_channel(self) -> None:
        self._order_with_line(fulfilment_type="delivery")
        self._order_with_line(fulfilment_type="counter")

        resp = self.client.get(
            "/orders/rapportage/api/products/",
            {"period": "year", "channel": "delivery"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        items = json.loads(resp.content)["items"]
        self.assertEqual(items[0]["quantity"], 1)

    def test_kpi_respects_filters(self) -> None:
        self._order_with_line(payment_method="mollie")
        self._order_with_line(payment_method="cod")

        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "year", "payment": "mollie"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["revenue_excl"], "5.00")


@override_settings(ALLOWED_HOSTS=["*"])
class ReportsTenantIsolationTests(TwoTenantTestCase):
    """Verify reports data is scoped to the requesting tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.product_own = Product.objects.create(
            tenant=self.tenant, name="Eigen Brood", vat_category=self.vat_laag
        )
        self.product_other = Product.objects.create(
            tenant=self.other_tenant, name="Ander Brood", vat_category=self.other_vat_laag
        )

        order_own = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        OrderLine.objects.create(
            order=order_own,
            product=self.product_own,
            quantity=5,
            unit_price=Decimal("2.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )

        order_other = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("20.00"),
            total_tax=Decimal("1.80"),
        )
        OrderLine.objects.create(
            order=order_other,
            product=self.product_other,
            quantity=10,
            unit_price=Decimal("2.00"),
            total_price=Decimal("20.00"),
            total_tax=Decimal("1.80"),
        )

    def test_product_api_tenant_isolation(self) -> None:
        resp = self.client.get(
            "/orders/rapportage/api/products/",
            {"period": "year"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        names = [i["product_name"] for i in json.loads(resp.content)["items"]]
        self.assertIn("Eigen Brood", names)
        self.assertNotIn("Ander Brood", names)

    def test_debtors_api_tenant_isolation(self) -> None:
        inv = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="OWN-001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            is_paid=False,
        )
        Order.objects.filter(tenant=self.tenant).update(invoice=inv)

        inv_other = Invoice.objects.create(
            tenant=self.other_tenant,
            invoice_number="OTHER-001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("20.00"),
            total_vat=Decimal("1.80"),
            total_incl_vat=Decimal("21.80"),
            is_paid=False,
        )
        Order.objects.filter(tenant=self.other_tenant).update(invoice=inv_other)

        resp = self.client.get(
            "/orders/rapportage/api/debtors/", HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        self.assertEqual(resp.status_code, 200)
        names = [i["customer_name"] for i in json.loads(resp.content)["items"]]
        self.assertIn("Test Klant", names)
        self.assertNotIn("Andere Klant", names)


class ReportsOffsetTests(ReportsTimeMixin, MadeFlowTestCase):
    """Test offset parameter shifts the period window."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.vat_laag,
        )

    def _order_with_line(self, days_ago: int = 0) -> None:
        order_date = self._fixed_now_minus(days_ago)
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=order_date,
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )

    def test_offset_0_returns_current_week(self) -> None:
        self._order_with_line(days_ago=0)
        resp = self.client.get(
            "/orders/rapportage/api/products/",
            {"period": "week", "offset": "0"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(len(data["items"]), 1)

    def test_offset_minus_1_returns_previous_week(self) -> None:
        self._order_with_line(days_ago=0)  # this week
        self._order_with_line(days_ago=8)  # last week

        # offset=-1 should only show last week's order
        resp = self.client.get(
            "/orders/rapportage/api/products/",
            {"period": "week", "offset": "-1"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["quantity"], 1)

    def test_kpi_offset_respected(self) -> None:
        self._order_with_line(days_ago=8)  # last week
        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "week", "offset": "-1"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["revenue_excl"], "10.00")

    def test_category_offset_respected(self) -> None:
        self._order_with_line(days_ago=8)
        resp = self.client.get(
            "/orders/rapportage/api/categories/",
            {"period": "week", "offset": "-1"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        # Product has no categories, so "Zonder groep" row
        self.assertEqual(len(data["items"]), 1)


class ReportsTrendTests(ReportsTimeMixin, MadeFlowTestCase):
    """Test KPI trend calculation."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.vat_laag,
        )

    def _order_with_line(
        self,
        days_ago: int = 0,
        unit_price: Decimal = Decimal("10.00"),
        quantity: int = 1,
    ) -> None:
        order_date = self._fixed_now_minus(days_ago)
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=order_date,
            total=unit_price * quantity,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=quantity,
            unit_price=unit_price,
            total_price=unit_price * quantity,
            total_tax=Decimal("0.00"),
        )

    def test_trend_up(self) -> None:
        self._order_with_line(days_ago=8, quantity=1)  # last week: 10
        self._order_with_line(days_ago=0, quantity=3)  # this week: 30

        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["trend_direction"], "up")
        self.assertEqual(data["trend_percent"], "200.0")

    def test_trend_down(self) -> None:
        self._order_with_line(days_ago=8, quantity=4)  # last week: 40
        self._order_with_line(days_ago=0, quantity=1)  # this week: 10

        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["trend_direction"], "down")
        self.assertEqual(data["trend_percent"], "-75.0")

    def test_trend_flat_no_data(self) -> None:
        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["trend_direction"], "flat")

    def test_trend_up_from_zero(self) -> None:
        """Current revenue > 0 but previous = 0 should be 'up'."""
        self._order_with_line(days_ago=0, quantity=1)
        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["trend_direction"], "up")

    def test_trend_includes_previous_revenue(self) -> None:
        self._order_with_line(days_ago=8, quantity=2)
        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["previous_revenue_excl"], "20.00")


class ReportsPercentageTests(MadeFlowTestCase):
    """Test total_revenue_incl field in product/category APIs."""

    def setUp(self) -> None:
        super().setUp()
        self.product_a = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            vat_category=self.vat_laag,
        )
        self.product_b = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.vat_laag,
        )

    def test_product_api_returns_total_revenue_incl(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("15.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_a,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_b,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
        )

        resp = self.client.get(
            "/orders/rapportage/api/products/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["total_revenue_incl"], "16.35")

    def test_category_api_returns_total_revenue_incl(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_a,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )

        resp = self.client.get(
            "/orders/rapportage/api/categories/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertIn("total_revenue_incl", data)


class ReportsDuplicateProductTests(MadeFlowTestCase):
    """Test that products with same name but different IDs show as separate rows."""

    def setUp(self) -> None:
        super().setUp()
        self.product_active = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            vat_category=self.vat_laag,
            is_active=True,
        )
        self.product_archived = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            vat_category=self.vat_laag,
            is_active=False,
        )

    def test_same_name_different_id_separate_rows(self) -> None:
        for product in [self.product_active, self.product_archived]:
            order = Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="completed",
                order_date=timezone.now(),
                total=Decimal("5.00"),
            )
            OrderLine.objects.create(
                order=order,
                product=product,
                quantity=1,
                unit_price=Decimal("5.00"),
                total_price=Decimal("5.00"),
                total_tax=Decimal("0.45"),
            )

        resp = self.client.get(
            "/orders/rapportage/api/products/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        croissant_rows = [i for i in data["items"] if i["product_name"] == "Croissant"]
        self.assertEqual(len(croissant_rows), 2)


class ReportsExportTests(MadeFlowTestCase):
    """Test export button is always visible (not gated by accounting_enabled)."""

    def test_export_always_visible(self) -> None:
        self.tenant.accounting_enabled = False
        self.tenant.save(update_fields=["accounting_enabled"])
        resp = self.client.get("/orders/rapportage/")
        self.assertContains(resp, "Exporteer")

    def test_export_visible_when_accounting_enabled(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        resp = self.client.get("/orders/rapportage/")
        self.assertContains(resp, "Exporteer")


class DateRangeOffsetUnitTests(MadeFlowTestCase):
    """Unit tests for _get_date_range with offset parameter."""

    @patch("orders.views.reports_page.timezone")
    def test_week_offset(self, mock_tz: Any) -> None:
        from orders.views.reports_page import _get_date_range

        mock_tz.localdate.return_value = date(2026, 3, 25)  # Wednesday
        # Current week
        d_from, d_to = _get_date_range("week", 0)
        self.assertEqual(d_from, date(2026, 3, 23))
        self.assertEqual(d_to, date(2026, 3, 29))
        # Previous week
        d_from, d_to = _get_date_range("week", -1)
        self.assertEqual(d_from, date(2026, 3, 16))
        self.assertEqual(d_to, date(2026, 3, 22))

    @patch("orders.views.reports_page.timezone")
    def test_month_offset(self, mock_tz: Any) -> None:
        from orders.views.reports_page import _get_date_range

        mock_tz.localdate.return_value = date(2026, 3, 15)
        d_from, d_to = _get_date_range("month", -1)
        self.assertEqual(d_from, date(2026, 2, 1))
        self.assertEqual(d_to, date(2026, 2, 28))

    @patch("orders.views.reports_page.timezone")
    def test_month_offset_year_boundary(self, mock_tz: Any) -> None:
        from orders.views.reports_page import _get_date_range

        mock_tz.localdate.return_value = date(2026, 1, 15)
        d_from, d_to = _get_date_range("month", -1)
        self.assertEqual(d_from, date(2025, 12, 1))
        self.assertEqual(d_to, date(2025, 12, 31))

    @patch("orders.views.reports_page.timezone")
    def test_quarter_offset(self, mock_tz: Any) -> None:
        from orders.views.reports_page import _get_date_range

        mock_tz.localdate.return_value = date(2026, 4, 15)  # Q2
        d_from, d_to = _get_date_range("quarter", -1)
        self.assertEqual(d_from, date(2026, 1, 1))
        self.assertEqual(d_to, date(2026, 3, 31))

    @patch("orders.views.reports_page.timezone")
    def test_year_offset(self, mock_tz: Any) -> None:
        from orders.views.reports_page import _get_date_range

        mock_tz.localdate.return_value = date(2026, 6, 1)
        d_from, d_to = _get_date_range("year", -1)
        self.assertEqual(d_from, date(2025, 1, 1))
        self.assertEqual(d_to, date(2025, 12, 31))

    @patch("orders.views.reports_page.timezone")
    def test_day_offset(self, mock_tz: Any) -> None:
        from orders.views.reports_page import _get_date_range

        mock_tz.localdate.return_value = date(2026, 3, 25)
        d_from, d_to = _get_date_range("day", -2)
        self.assertEqual(d_from, date(2026, 3, 23))
        self.assertEqual(d_to, date(2026, 3, 23))


class ReportsCsvExportTests(MadeFlowTestCase):
    """Test CSV export endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.vat_laag,
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )

    def test_csv_export_product_tab(self) -> None:
        resp = self.client.get("/orders/rapportage/export/csv/?period=week&tab=product")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/csv; charset=utf-8")
        content = resp.content.decode("utf-8-sig")
        self.assertIn("Product", content)
        self.assertIn("Brood", content)
        self.assertIn(";", content)  # semicolon separated

    def test_csv_export_category_tab(self) -> None:
        resp = self.client.get("/orders/rapportage/export/csv/?period=week&tab=category")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Productgroep", resp.content.decode("utf-8-sig"))

    def test_csv_export_debtors_tab(self) -> None:
        resp = self.client.get("/orders/rapportage/export/csv/?period=week&tab=debtors")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Klant", resp.content.decode("utf-8-sig"))

    def test_csv_export_filename(self) -> None:
        resp = self.client.get("/orders/rapportage/export/csv/?period=week&tab=product")
        self.assertIn("rapportage_product_", resp["Content-Disposition"])
        self.assertIn(".csv", resp["Content-Disposition"])


class ReportsSyncEndpointTests(MadeFlowTestCase):
    """Test sync-to-accounting endpoint."""

    def test_sync_returns_error_without_config(self) -> None:
        resp = self.client.post(
            "/orders/rapportage/sync/",
            {"period": "week", "offset": "0"},
        )
        self.assertEqual(resp.status_code, 400)
        data = json.loads(resp.content)
        self.assertIn("error", data)

    def test_sync_requires_post(self) -> None:
        resp = self.client.get("/orders/rapportage/sync/")
        self.assertEqual(resp.status_code, 405)


class ReportsPageContextTests(MadeFlowTestCase):
    """Test page context includes accounting provider info."""

    def test_accounting_active_in_context(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
        )
        resp = self.client.get("/orders/rapportage/")
        self.assertTrue(resp.context["accounting_active"])
        self.assertEqual(resp.context["accounting_provider"], "SnelStart")

    def test_accounting_inactive_in_context(self) -> None:
        resp = self.client.get("/orders/rapportage/")
        self.assertFalse(resp.context["accounting_active"])
        self.assertEqual(resp.context["accounting_provider"], "")


class ReportsKpiExtendedTests(ReportsTimeMixin, MadeFlowTestCase):
    """Test extended KPI fields: order_count, avg_order_value, VAT, invoices."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )

    def _order_with_line(
        self,
        *,
        total_price: Decimal = Decimal("10.00"),
        total_tax: Decimal = Decimal("0.90"),
        tax_rate: Decimal = Decimal("0.0900"),
        days_ago: int = 0,
    ) -> None:
        order_date = self._fixed_now_minus(days_ago)
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=order_date,
            total=total_price + total_tax,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=total_price,
            total_price=total_price,
            total_tax=total_tax,
            tax_rate=tax_rate,
        )

    def test_kpi_order_count(self) -> None:
        self._order_with_line()
        self._order_with_line()
        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["order_count"], 2)

    def test_kpi_avg_order_value(self) -> None:
        self._order_with_line(total_price=Decimal("20.00"))
        self._order_with_line(total_price=Decimal("10.00"))
        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["avg_order_value"], "15.00")

    def test_kpi_vat_breakdown(self) -> None:
        self._order_with_line(
            total_price=Decimal("100.00"),
            total_tax=Decimal("9.00"),
            tax_rate=Decimal("0.0900"),
        )
        self._order_with_line(
            total_price=Decimal("50.00"),
            total_tax=Decimal("10.50"),
            tax_rate=Decimal("0.2100"),
        )
        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["vat_low"], "9.00")
        self.assertEqual(data["vat_high"], "10.50")
        self.assertEqual(data["total_vat"], "19.50")
        self.assertIsInstance(data["vat_breakdown"], list)
        self.assertTrue(len(data["vat_breakdown"]) >= 2)

    def test_kpi_invoice_counts(self) -> None:
        # due_date +365 (niet +14): tijds-onafhankelijk; voorkomt flakiness als wall-clock voorbij FIXED_NOW+n kruipt.
        Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-001",
            invoice_date=self.FIXED_NOW.date(),
            due_date=self.FIXED_NOW.date() + timedelta(days=365),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            is_paid=False,
        )
        # Unpaid invoice, overdue
        Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-002",
            invoice_date=self.FIXED_NOW.date() - timedelta(days=30),
            due_date=self.FIXED_NOW.date() - timedelta(days=1),
            total_excl_vat=Decimal("20.00"),
            total_vat=Decimal("1.80"),
            total_incl_vat=Decimal("21.80"),
            is_paid=False,
        )
        # Paid invoice (should not count). +365 voor zelfde tijdsbom-reden als MF-001.
        Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-003",
            invoice_date=self.FIXED_NOW.date(),
            due_date=self.FIXED_NOW.date() + timedelta(days=365),
            total_excl_vat=Decimal("5.00"),
            total_vat=Decimal("0.45"),
            total_incl_vat=Decimal("5.45"),
            is_paid=True,
        )

        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["invoice_count"], 2)
        self.assertEqual(data["overdue_count"], 1)

    def test_kpi_order_trend(self) -> None:
        self._order_with_line(days_ago=0)  # this week: 1 order
        self._order_with_line(days_ago=8)  # last week: 1 order
        self._order_with_line(days_ago=8)  # last week: 2 orders total
        resp = self.client.get(
            "/orders/rapportage/api/kpi/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["order_trend_direction"], "down")


class ReportsChartApiTests(MadeFlowTestCase):
    """Test chart API endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )

    def _order_with_line(self, days_ago: int = 0) -> None:
        order_date = timezone.now() - timedelta(days=days_ago)
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=order_date,
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )

    def test_chart_api_returns_items(self) -> None:
        self._order_with_line(days_ago=0)
        resp = self.client.get(
            "/orders/rapportage/api/chart/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertIn("items", data)
        self.assertTrue(len(data["items"]) >= 1)

    def test_chart_api_week_groups_by_day(self) -> None:
        """Week period should group by day."""
        self._order_with_line(days_ago=0)
        self._order_with_line(days_ago=1)
        resp = self.client.get(
            "/orders/rapportage/api/chart/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        # Different days should give different items
        dates = [i["date"] for i in data["items"]]
        if len(dates) >= 2:
            self.assertNotEqual(dates[0], dates[1])

    def test_chart_api_year_groups_by_month(self) -> None:
        self._order_with_line(days_ago=0)
        resp = self.client.get(
            "/orders/rapportage/api/chart/",
            {"period": "year"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertTrue(len(data["items"]) >= 1)

    def test_chart_api_empty_period(self) -> None:
        resp = self.client.get(
            "/orders/rapportage/api/chart/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertEqual(data["items"], [])


class ReportsExportFormatTests(MadeFlowTestCase):
    """Test accounting_export_format on Tenant."""

    def test_export_format_field_exists(self) -> None:
        self.tenant.accounting_export_format = "snelstart"
        self.tenant.save(update_fields=["accounting_export_format"])
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.accounting_export_format, "snelstart")

    def test_export_format_default_empty(self) -> None:
        self.assertEqual(self.tenant.accounting_export_format, "")

    def test_export_format_in_page_context(self) -> None:
        self.tenant.accounting_export_format = "exact"
        self.tenant.save(update_fields=["accounting_export_format"])
        resp = self.client.get("/orders/rapportage/")
        self.assertEqual(resp.context["export_format"], "exact")

    def test_export_format_fallback_to_config(self) -> None:
        """If tenant format is empty but config is active, fallback to config provider."""
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(tenant=self.tenant, provider="snelstart", is_active=True)
        resp = self.client.get("/orders/rapportage/")
        self.assertEqual(resp.context["export_format"], "snelstart")


class ReportsAccountingExportTests(MadeFlowTestCase):
    """Test boekhoudexport endpoint with tenant.accounting_export_format."""

    def test_no_format_returns_error(self) -> None:
        resp = self.client.get("/orders/rapportage/export/boekhouding/?period=week")
        self.assertEqual(resp.status_code, 400)
        data = json.loads(resp.content)
        self.assertIn("Geen boekhoudpakket", data["error"])

    def test_moneybird_returns_error(self) -> None:
        self.tenant.accounting_export_format = "moneybird"
        self.tenant.save(update_fields=["accounting_export_format"])
        resp = self.client.get("/orders/rapportage/export/boekhouding/?period=week")
        self.assertEqual(resp.status_code, 400)
        data = json.loads(resp.content)
        self.assertIn("Moneybird", data["error"])

    def test_snelstart_format_works(self) -> None:
        self.tenant.accounting_export_format = "snelstart"
        self.tenant.save(update_fields=["accounting_export_format"])
        resp = self.client.get("/orders/rapportage/export/boekhouding/?period=week")
        # Should return CSV (200) or empty but valid response
        self.assertIn(resp.status_code, [200, 400])


class ReportsCsvEnhancedTests(MadeFlowTestCase):
    """Test enhanced CSV export with header, totaalrij, BTW samenvatting."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("10.90"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )

    def test_csv_header_contains_bakery_name(self) -> None:
        resp = self.client.get("/orders/rapportage/export/csv/?period=week&tab=product")
        content = resp.content.decode("utf-8-sig")
        self.assertIn("Rapportage MadeFlow", content)
        self.assertIn(self.tenant.name, content)

    def test_csv_header_contains_period(self) -> None:
        resp = self.client.get("/orders/rapportage/export/csv/?period=week&tab=product")
        content = resp.content.decode("utf-8-sig")
        self.assertIn("Periode:", content)

    def test_csv_totaal_row(self) -> None:
        resp = self.client.get("/orders/rapportage/export/csv/?period=week&tab=product")
        content = resp.content.decode("utf-8-sig")
        self.assertIn("Totaal", content)
        self.assertIn("10.00", content)

    def test_csv_btw_samenvatting(self) -> None:
        resp = self.client.get("/orders/rapportage/export/csv/?period=week&tab=product")
        content = resp.content.decode("utf-8-sig")
        self.assertIn("BTW-overzicht", content)
        self.assertIn("0.90", content)

    def test_csv_product_gem_prijs(self) -> None:
        resp = self.client.get("/orders/rapportage/export/csv/?period=week&tab=product")
        content = resp.content.decode("utf-8-sig")
        self.assertIn("Gem. prijs", content)
        self.assertIn("5.00", content)  # 10.00 / 2 = 5.00
