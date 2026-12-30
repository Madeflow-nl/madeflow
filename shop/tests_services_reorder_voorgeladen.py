"""Voorgeladen regels (``with_reorder_data``): zelfde mandje, zonder query per bestelling."""

from __future__ import annotations

from decimal import Decimal

from orders.models import Order, OrderLine
from orders.services.order_create import OrderLineInput
from orders.tests_services_gift_checkout import GiftCheckoutBase
from shop.services.reorder import build_cart_items_from_order, with_reorder_data


class WithReorderDataTests(GiftCheckoutBase):
    def setUp(self) -> None:
        super().setUp()
        self.order: Order
        self.order, _token = self._create([OrderLineInput(product_id=self.extra.pk, quantity=2)])
        OrderLine.objects.create(
            order=self.order,
            product=self.gift_product,
            quantity=1,
            unit_price=Decimal("0.80"),
            total_price=Decimal("0.80"),
            total_tax=Decimal("0.07"),
            tax_rate=Decimal("0.0900"),
        )
        self.prijzen = {self.extra.pk: Decimal("1.00"), self.gift_product.pk: Decimal("1.00")}

    def test_zelfde_mandje_en_geen_query_met_voorgeladen_regels(self) -> None:
        los = build_cart_items_from_order(self.order, price_lookup=self.prijzen)
        regels = list(with_reorder_data(self.order.lines.all(), self.order.tenant_id))
        with self.assertNumQueries(0):
            samen = build_cart_items_from_order(self.order, price_lookup=self.prijzen, lines=regels)
        self.assertEqual(samen, los)
        self.assertEqual([item["product_id"] for item in samen[0]], [self.extra.pk])

    def test_cadeaucheck_kijkt_alleen_binnen_de_eigen_bakkerij(self) -> None:
        def cadeau(tenant_id: int) -> set[int | None]:
            regels = with_reorder_data(self.order.lines.all(), tenant_id)
            rijen = regels.values_list("product_id", "is_gift_product")  # type: ignore[misc]
            return {product_id for product_id, is_cadeau in rijen if is_cadeau}

        self.assertEqual(cadeau(self.order.tenant_id), {self.gift_product.pk})
        self.assertEqual(cadeau(self.order.tenant_id + 999), set())
