"""Tests voor de R5b product-picker include in de order-detail modal."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import PriceCategory, Product


class PickerModalTestBase(TestCase):
    """OWNER-user + order, zodat staff_level >= 40 checks in modal slagen."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="baker", password="testpass123", is_staff=True
        )
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_order": 0, "is_default": True},
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
            price_category=self.retail,
        )
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(name="Croissant", tenant=self.tenant)

    def _create_order(self, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "pickup_location": self.location,
            "total": Decimal("25.00"),
            "is_seen": True,
            "fulfilment_type": "pickup",
        }
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("25.00"),
        )
        return order

    def _get_html(self, order: Order) -> str:
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")


class PickerIncludeRenderTests(PickerModalTestBase):
    """De gedeelde include en factory hangen aan de modal-overlay."""

    def test_picker_factory_mounted_in_modal(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn('x-data="productPicker(', html)

    def test_picker_passes_order_id_and_category(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn(f"orderId: {order.pk}", html)
        self.assertIn("priceCategory: 'retail'", html)

    def test_picker_listens_on_add_event(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn('@product-picker:add="addLine($event.detail)"', html)

    def test_picker_script_loaded(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("js/product-picker.js", html)

    def test_picker_renders_tile_grid_or_list(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("pos-product-grid", html)
        self.assertIn("pos-product-list", html)

    def test_picker_has_category_tabs(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("pos-category-tabs", html)
        self.assertIn("selectCategory('all')", html)

    def test_picker_has_qty_badge(self) -> None:
        """R5d: picker toont aantal-badge bij producten die al in order zitten."""
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("pos-tile-qty-badge", html)
        self.assertIn("getQtyInLines(p.id)", html)
        self.assertIn("lineQuantityFn:", html)
        self.assertIn("qtyInOrder(pid)", html)


class PickerModalRemovesOldUiTests(PickerModalTestBase):
    """De oude batch-select tabel en aantal-input zijn verdwenen."""

    def test_old_product_table_removed(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertNotIn("order-detail-product-table", html)

    def test_old_quantity_input_removed(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertNotIn("product-quantity-input", html)


class PickerModalContextTests(PickerModalTestBase):
    """Modal toont alleen voor staff_level >= 40."""

    def test_modal_hidden_for_employee_level(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_EMPLOYEE
        )
        order = self._create_order()
        html = self._get_html(order)
        self.assertNotIn("product-modal", html)
