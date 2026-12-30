"""Onder de drempel speelt het cadeau nergens mee; boeking en hoofdproduct gaan niet (koude blik C)."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from orders.models import Order
from orders.services.order_create import OrderLineInput
from products.models import Product
from promotions.models import PromoCode, PromoRedemption
from promotions.services.redemption import (
    PROMO_NOT_WITH_BOEKING,
    PromoError,
    promo_for_order,
)
from promotions.tests_services_redemption import PromoOpzet


class PromoThresholdTests(PromoOpzet):
    def _onder(self) -> list[OrderLineInput]:
        return [OrderLineInput(product_id=self.mandje.pk, quantity=1)]  # 25,00

    def test_below_threshold_ignores_sold_out_reward(self) -> None:
        prepared = self._prepare()
        Product.objects.filter(pk=self.reward.pk).update(houd_voorraad=True)
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        order = self._bestel(self._onder(), prepared)
        self.assertFalse(order.lines.filter(product=self.reward).exists())
        self.assertFalse(PromoRedemption.objects.exists())

    def test_below_threshold_ignores_reward_availability(self) -> None:
        prepared = self._prepare()
        dag = self._bestel(self._onder(), None).pickup_date
        assert dag is not None
        andere_dag = dag.isoweekday() % 7 + 1  # isoweekday 1-7, de dag erna
        Product.objects.filter(pk=self.reward.pk).update(available_days=[andere_dag])
        order = self._bestel(self._onder(), prepared)
        self.assertEqual(order.lines.count(), 1)

    def test_boeking_with_code_is_refused(self) -> None:
        boeking = self._product("Workshop", "60.00", is_boeking=True)
        before = Order.objects.count()
        with self.assertRaisesMessage(PromoError, PROMO_NOT_WITH_BOEKING):
            self._bestel([OrderLineInput(product_id=boeking.pk, quantity=1)], self._prepare())
        self.assertEqual(Order.objects.count(), before)

    def test_promo_for_order_decides_on_priced_lines(self) -> None:
        prepared = self._prepare()

        def decide(quantity: int) -> object:
            return promo_for_order(
                prepared,
                tenant=self.tenant,
                lines=[OrderLineInput(product_id=self.mandje.pk, quantity=quantity)],
                products={self.mandje.pk: self.mandje},
                price_category=self.price_category,
                account=None,
            )

        self.assertEqual(decide(2), prepared)  # 50,00
        self.assertIsNone(decide(1))  # 25,00

    def test_reward_cannot_be_boeking_or_main_product_with_variants(self) -> None:
        boeking = self._product("Workshop", "60.00", is_boeking=True)
        hoofd = self._product("Meel", "5.00", alleen_via_varianten=True)
        self._product("Meel", "5.00", parent=hoofd, variant_name="1 kg")
        for product in (boeking, hoofd):
            with self.subTest(product=product.name), self.assertRaises(ValidationError):
                PromoCode(
                    tenant=self.tenant,
                    code="ANDERS1",
                    reward_product=product,
                    min_amount_incl=Decimal("0"),
                    starts_at=self.promo.starts_at,
                    ends_at=self.promo.ends_at,
                ).save()
