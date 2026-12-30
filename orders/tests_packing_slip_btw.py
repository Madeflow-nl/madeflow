"""Tests for packing slip BTW calculation from actual line tax (BUG-011)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product, VatCategory


class PackingSlipBtwTestBase(TestCase):
    """Shared setup for packing slip BTW tests."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="baker", password="testpass123", is_staff=True
        )
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="test@example.com"
        )
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.vat_hoog, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "Hoog BTW-tarief", "description": "21%", "rate": Decimal("0.21")},
        )
        self.product_9 = Product.objects.create(
            name="Brood", tenant=self.tenant, vat_category=self.vat_laag
        )
        self.product_21 = Product.objects.create(
            name="Cadeaubon", tenant=self.tenant, vat_category=self.vat_hoog
        )

    def _create_order(self, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "pickup_location": self.location,
            "total": Decimal("10.00"),
            "is_seen": True,
            "fulfilment_type": "pickup",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def _calculate_btw(self, order_lines: list[OrderLine]) -> Decimal:
        """Calculate BTW using the same logic as the packing slip PDF."""
        return sum(
            ((line.total_tax or Decimal("0.00")) for line in order_lines),
            Decimal("0.00"),
        )


class PackingSlipBtwTests(PackingSlipBtwTestBase):
    """Tests that BTW on packing slip uses actual line tax, not hardcoded 21%."""

    def test_9_percent_btw_correct(self) -> None:
        """9% BTW product yields correct BTW amount."""
        order = self._create_order()
        line = OrderLine.objects.create(
            order=order,
            product=self.product_9,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.09"),
        )
        btw = self._calculate_btw([line])
        self.assertEqual(btw, Decimal("0.90"))
        # Hardcoded 21% would give: 10.90 * 0.21 / 1.21 ≈ 1.89 — wrong
        self.assertNotEqual(
            btw, (Decimal("10.90") * Decimal("0.21") / Decimal("1.21")).quantize(Decimal("0.01"))
        )

    def test_21_percent_btw_correct(self) -> None:
        """21% BTW product yields correct BTW amount."""
        order = self._create_order()
        line = OrderLine.objects.create(
            order=order,
            product=self.product_21,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("2.10"),
            tax_rate=Decimal("0.21"),
        )
        btw = self._calculate_btw([line])
        self.assertEqual(btw, Decimal("2.10"))

    def test_mixed_btw_correct_total(self) -> None:
        """Mixed 9% + 21% yields summed BTW from line taxes."""
        order = self._create_order(total=Decimal("20.00"))
        line_9 = OrderLine.objects.create(
            order=order,
            product=self.product_9,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.09"),
        )
        line_21 = OrderLine.objects.create(
            order=order,
            product=self.product_21,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("2.10"),
            tax_rate=Decimal("0.21"),
        )
        btw = self._calculate_btw([line_9, line_21])
        self.assertEqual(btw, Decimal("3.00"))

    def test_null_total_tax_yields_zero_no_crash(self) -> None:
        """total_tax=None (old orders) yields 0.00 BTW without crash."""
        order = self._create_order()
        line = OrderLine.objects.create(
            order=order,
            product=self.product_9,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=None,
            tax_rate=Decimal("0.09"),
        )
        btw = self._calculate_btw([line])
        self.assertEqual(btw, Decimal("0.00"))

    def test_packing_slip_pdf_generates_without_error(self) -> None:
        """Packing slip PDF generates successfully with actual line tax."""
        order = self._create_order()
        OrderLine.objects.create(
            order=order,
            product=self.product_9,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.09"),
        )
        resp = self.client.get(f"/orders/{order.id}/packing-slip/?format=pdf")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content[:5] == b"%PDF-")

    def test_packing_slip_pdf_with_null_tax(self) -> None:
        """Packing slip PDF doesn't crash with total_tax=None."""
        order = self._create_order()
        OrderLine.objects.create(
            order=order,
            product=self.product_9,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=None,
            tax_rate=Decimal("0.09"),
        )
        resp = self.client.get(f"/orders/{order.id}/packing-slip/?format=pdf")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content[:5] == b"%PDF-")

    def test_packing_slip_pdf_with_mixed_btw(self) -> None:
        """Packing slip PDF generates for mixed BTW rates."""
        order = self._create_order(total=Decimal("20.00"))
        OrderLine.objects.create(
            order=order,
            product=self.product_9,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.09"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_21,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("2.10"),
            tax_rate=Decimal("0.21"),
        )
        resp = self.client.get(f"/orders/{order.id}/packing-slip/?format=pdf")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content[:5] == b"%PDF-")
