"""Voorbereiding bewaart invoervolgorde en laadt alleen tenantgebonden producten."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, PickupLocation
from orders.services.order_create import OrderLineInput
from orders.services.order_create_prepare import prepare_order_lines
from products.models import Product


class OrderCreatePrepareTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )

    def test_preparation_preserves_original_lines_without_writing_an_order(self) -> None:
        lines = [OrderLineInput(product_id=self.product.pk, quantity=2)]
        with self.assertNumQueries(3):
            result = prepare_order_lines(
                tenant=self.tenant,
                lines=lines,
                fulfilment_type="pickup",
                pickup_date=timezone.localdate(),
                pickup_location=self.location,
            )
        self.assertIs(result.checked_lines, lines)
        self.assertEqual(result.products, {self.product.pk: self.product})
        self.assertEqual(result.price_category, self.price_category)
        self.assertIsNone(result.promo)
        self.assertEqual(lines[0].quantity, 2)
        self.assertFalse(Order.objects.exists())

    def test_invalid_lines_and_missing_location_fail_before_product_queries(self) -> None:
        with self.assertNumQueries(0), self.assertRaisesMessage(ValueError, "OF een product"):
            prepare_order_lines(
                tenant=self.tenant, lines=[OrderLineInput()], fulfilment_type="pickup"
            )
        with self.assertNumQueries(0), self.assertRaisesMessage(ValueError, "pickup_location"):
            prepare_order_lines(
                tenant=self.tenant,
                lines=[OrderLineInput(product_id=self.product.pk)],
                fulfilment_type="pickup",
                pickup_date=timezone.localdate(),
            )

    def test_foreign_product_is_not_loaded(self) -> None:
        with self.assertNumQueries(1), self.assertRaisesMessage(ValueError, "not found"):
            prepare_order_lines(
                tenant=self.other_tenant,
                lines=[OrderLineInput(product_id=self.product.pk)],
                fulfilment_type="counter",
            )
        self.assertFalse(Order.objects.exists())

    def test_free_lines_need_only_the_tenants_price_category(self) -> None:
        lines = [OrderLineInput(free_amount=Decimal("1.00"), vat_category_id=self.vat_laag.pk)]
        with self.assertNumQueries(1):
            result = prepare_order_lines(tenant=self.tenant, lines=lines, fulfilment_type="counter")
        self.assertIs(result.checked_lines, lines)
        self.assertEqual(result.products, {})
        self.assertEqual(result.price_category.tenant_id, self.tenant.pk)
