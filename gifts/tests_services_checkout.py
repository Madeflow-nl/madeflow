"""Kleine cadeauhelpers voor de checkout: inputvorm, capaciteitsregel en voorcontrole."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from gifts.services.checkout import (
    GIFT_CHOOSE_PAYMENT,
    GIFT_REPLAY_MISMATCH,
    gift_credential_from,
    gift_replay_refusal,
    order_line_inputs,
    prepare_webshop_gift,
    settle_replayed_gift_order,
)
from gifts.services.quote import GiftCredential
from gifts.services.redemption import gift_capacity_line, prepare_gift_redemption
from gifts.tests_services_quote import make_gift_setup
from orders.models import Order, PickupLocation
from orders.services.webshop_checkout import CheckoutValidationError
from products.models import Product, ProductPrice


class GiftCheckoutHelperTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.grant = make_gift_setup(self.tenant, self.vat_laag, self.price_category)
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def _data(self, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "lines": [],
            "fulfilment_type": "pickup",
            "payment_method": "",
            "pickup_date": timezone.localdate() + timedelta(days=2),
            "pickup_location_id": self.location.pk,
            "gift_code": self.grant.code,
        }
        data.update(overrides)
        return data

    def test_gift_credential_from_strips_and_ignores_missing(self) -> None:
        self.assertEqual(gift_credential_from({"gift_code": " A "}), GiftCredential(code="A"))
        self.assertFalse(gift_credential_from({}).present)

    def test_order_line_inputs_keeps_options_and_text(self) -> None:
        lines = order_line_inputs(
            {"lines": [{"product_id": 7, "quantity": 2, "selected_option_ids": [3]}]}
        )
        self.assertEqual((lines[0].product_id, lines[0].quantity), (7, 2))
        self.assertEqual(lines[0].selected_option_ids, [3])

    def test_gift_capacity_line_is_one_gift_unit(self) -> None:
        redemption = prepare_gift_redemption(self.tenant, GiftCredential(code=self.grant.code))
        line = gift_capacity_line(redemption)
        self.assertEqual((line.product_id, line.quantity), (self.grant.product_id, 1))

    def test_prepare_webshop_gift_zero_needs_no_payment(self) -> None:
        self.assertIsNone(prepare_webshop_gift(tenant=self.tenant, account=None, data={}))
        gift = prepare_webshop_gift(tenant=self.tenant, account=None, data=self._data())
        assert gift is not None
        self.assertEqual((gift.payment_method, gift.quoted_total), ("", Decimal("0.00")))
        self.assertEqual(gift.redemption.grant_id, self.grant.pk)

    def test_prepare_webshop_gift_with_balance_needs_payment_choice(self) -> None:
        extra = Product.objects.create(
            tenant=self.tenant, name="Bol", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=extra, category=self.price_category, price=Decimal("1.00")
        )
        data = self._data(lines=[{"product_id": extra.pk, "quantity": 1}])
        with self.assertRaisesMessage(CheckoutValidationError, GIFT_CHOOSE_PAYMENT):
            prepare_webshop_gift(tenant=self.tenant, account=None, data=data)
        with self.assertRaises(CheckoutValidationError):
            prepare_webshop_gift(
                tenant=self.tenant, account=None, data=self._data(fulfilment_type="delivery")
            )

    def test_gift_replay_refusal_for_normal_order_with_code(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("0"),
        )
        credential = GiftCredential(code=self.grant.code)
        self.assertEqual(
            gift_replay_refusal(order, credential, recurring=False), (GIFT_REPLAY_MISMATCH, 409)
        )
        self.assertIsNone(gift_replay_refusal(order, GiftCredential(), recurring=False))
        settle_replayed_gift_order(order)
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
