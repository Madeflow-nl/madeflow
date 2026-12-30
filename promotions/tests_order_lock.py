"""Een actiecode-order valt onder dezelfde grendels als een cadeauorder (koude blik 13 okt, A).

Zonder grendel kon een klant bij "Wijzigen" de gratis zak ophogen (10 x EUR 0), gaf
weghalen een 500 (PROTECT), zette "Bestel opnieuw" de zak voor de volle prijs in het
mandje en konden splitsen en een vaste bestelling de gratis eenheid dupliceren.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from gifts.services.order_policy import (
    ensure_order_not_gift_template,
    gift_line_ids,
    order_has_gift,
)
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_edit import OrderEditNotAllowed, OrderEditService
from orders.services.order_split import _split_refusal
from pricing.utils import incl_to_excl
from products.models import Product, ProductPrice
from promotions.models import PromoCode
from promotions.services.redemption import prepare_promo_redemption
from shop.services.reorder import build_cart_items_from_order


class PromoOrderLockTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.reward = self._product("Tarwebloem", "13.25")
        self.mandje = self._product("Rijsmandje", "25.00")
        PromoCode.objects.create(
            tenant=self.tenant,
            code="GRAANBROEDERS5",
            reward_product=self.reward,
            min_amount_incl=Decimal("50.00"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
        )
        self.order, _t = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.mandje.pk, quantity=2)],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            pickup_date=timezone.localdate() + timedelta(days=3),
            pickup_location=PickupLocation.objects.create(tenant=self.tenant, name="Winkel"),
            promo=prepare_promo_redemption(self.tenant, "GRAANBROEDERS5", "anne@example.com"),
        )
        self.gratis = self.order.lines.get(product=self.reward)
        self.betaald = self.order.lines.get(product=self.mandje)

    def _product(self, naam: str, incl: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=incl_to_excl(Decimal(incl), self.vat_laag.rate),
        )
        return product

    def test_policy_sees_the_promo_line(self) -> None:
        self.assertTrue(order_has_gift(self.order))
        self.assertEqual(gift_line_ids(self.order), {self.gratis.pk})

    def test_customer_cannot_raise_the_free_bag(self) -> None:
        with self.assertRaises(OrderEditNotAllowed):
            OrderEditService().update_order_lines_for_customer(
                self.order, [(self.mandje.pk, 2), (self.reward.pk, 10)]
            )
        self.gratis.refresh_from_db()
        self.assertEqual(self.gratis.quantity, 1)

    def test_backoffice_cannot_remove_or_change_the_free_line(self) -> None:
        keep = {"line_id": self.betaald.pk, "quantity": 2, "price": Decimal("25.00")}
        free = {"line_id": self.gratis.pk, "quantity": 1, "price": Decimal("0")}
        for updates in ([keep], [keep, {**free, "quantity": 3}], [keep, {**free, "price": 5}]):
            with self.subTest(updates=updates), self.assertRaises(OrderEditNotAllowed):
                OrderEditService().update_order_lines(self.order, updates)
        self.assertTrue(self.order.lines.filter(pk=self.gratis.pk).exists())

    def test_no_split_and_no_recurring_template(self) -> None:
        self.assertIsNotNone(_split_refusal(self.order))
        with self.assertRaises(ValueError):
            ensure_order_not_gift_template(self.order)

    def test_reorder_skips_the_free_line(self) -> None:
        items, _skipped = build_cart_items_from_order(self.order)
        self.assertEqual([item["product_id"] for item in items], [self.mandje.pk])
