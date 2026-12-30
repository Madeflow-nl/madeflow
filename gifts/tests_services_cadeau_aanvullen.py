"""Een met Mollie betaalde cadeauorder kan de klant aanvullen; de cadeauregel blijft staan.

Aanleiding (Wilma, 26 nov 2026): door het cadeau in een betaalde zondagbestelling kon ze er
geen brood bij doen.
"""

from __future__ import annotations

from gifts.services.order_policy import (
    GIFT_LINE_LOCKED,
    GIFT_ORDER_LOCKED,
    customer_gift_locked,
    customer_may_add_to_gift_order,
    ensure_customer_lines_editable,
)
from gifts.tests_services_order_policy import GiftOrderPolicyBase
from orders.models import Order, OrderLine
from orders.services.order_edit import OrderEditNotAllowed, OrderEditService
from payments.models import Payment


class BetaaldeCadeauorderAanvullenTests(GiftOrderPolicyBase):
    def _betaal_online(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(payment_method="mollie", status="processing")
        self.order.refresh_from_db()
        Payment.objects.create(
            order=self.order, status="paid", amount=self.order.total, method="mollie"
        )

    def _regels(self, cadeau: int = 1, extra: int = 3) -> list[tuple[int, int]]:
        regels = [(self.extra.pk, extra)]
        if cadeau:
            regels.append((self.gift_product.pk, cadeau))
        return regels

    def test_onbetaalde_cadeauorder_blijft_dicht(self) -> None:
        self.assertFalse(customer_may_add_to_gift_order(self.order))
        self.assertTrue(customer_gift_locked(self.order))
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_ORDER_LOCKED):
            ensure_customer_lines_editable(self.order, self._regels())

    def test_betaalde_cadeauorder_mag_de_rest_wijzigen(self) -> None:
        self._betaal_online()
        self.assertTrue(customer_may_add_to_gift_order(self.order))
        self.assertFalse(customer_gift_locked(self.order))
        ensure_customer_lines_editable(self.order, self._regels())
        OrderEditService().update_order_lines_for_customer(self.order, self._regels())
        self.assert_gift_intact()
        self.assertEqual(OrderLine.objects.get(pk=self.extra_line.pk).quantity, 3)

    def test_cadeauregel_blijft_precies_staan(self) -> None:
        self._betaal_online()
        for regels in (self._regels(cadeau=0), self._regels(cadeau=2)):
            with self.subTest(regels=regels):
                with self.assertRaises(OrderEditNotAllowed) as ctx:
                    ensure_customer_lines_editable(self.order, regels)
                self.assertIn(str(ctx.exception), {GIFT_LINE_LOCKED, GIFT_ORDER_LOCKED})
        self.assert_gift_intact()

    def test_zonder_nieuwe_regels_blijft_een_cadeauorder_dicht(self) -> None:
        self._betaal_online()
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_ORDER_LOCKED):
            ensure_customer_lines_editable(self.order)
