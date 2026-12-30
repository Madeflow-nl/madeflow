"""Spec 25: veilige replay, geen cadeau in herhaling, geen tweede cadeau na annulering.

Plus de minimale vangnetten uit de MVP-cut: herbestellen neemt de cadeauregel niet
mee en een cadeauorder splitsen wordt geweigerd.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.test import override_settings
from rest_framework.test import APIClient

from gifts.models import GiftGrant
from gifts.services.checkout import (
    GIFT_REPLAY_MISMATCH,
    gift_replay_refusal,
    settle_replayed_gift_order,
)
from gifts.services.issuance import issue_signup_gift
from gifts.services.quote import GIFT_NO_RECURRING, GIFT_USED, GiftCredential
from orders.models import Order
from orders.services.order_split import OrderSplitService
from orders.services.order_status import OrderStatusService
from orders.services.webshop_checkout import CheckoutValidationError, replay_webshop_order
from orders.tests_services_gift_checkout import GiftCheckoutBase
from recurring_orders.services.checkout_intent import (
    CheckoutIntentValidationError,
    save_checkout_intent,
)
from shop.services.reorder import build_cart_items_from_order

KEY_1 = "11111111-1111-4111-8111-111111111111"
KEY_2 = "22222222-2222-4222-8222-222222222222"


@override_settings(RATELIMIT_ENABLE=False)
@patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class GiftReplayHttpTests(GiftCheckoutBase):
    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.key = str(uuid4())

    def _payload(self, **overrides: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "customer_name": "Anne",
            "customer_email": "anne@example.com",
            "customer_phone": "0612345678",
            "lines": [],
            "fulfilment_type": "pickup",
            "pickup_date": self.pickup_date.isoformat(),
            "pickup_location_id": self.location.pk,
            "gift_code": self.grant.code,
            "idempotency_key": self.key,
        }
        data.update(overrides)
        return data

    def _post(self, payload: dict[str, Any]) -> Any:
        return self.api.post("/api/orders/", payload, format="json")

    def test_lost_response_restores_same_order(self, *_mocks: MagicMock) -> None:
        first = self._post(self._payload())
        self.assertEqual(first.status_code, 201, first.content)
        second = self._post(self._payload())
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["order_id"], first.json()["order_id"])
        self.assertEqual(Order.objects.count(), 1)

    def test_code_with_new_key_reveals_nothing(self, *_mocks: MagicMock) -> None:
        first = self._post(self._payload())
        again = self._post(self._payload(idempotency_key=str(uuid4())))
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.json(), {"error": GIFT_USED})
        self.assertNotIn(first.json()["order_number"], again.content.decode())
        self.assertEqual(Order.objects.count(), 1)

    def test_same_key_without_or_with_other_gift_is_refused(self, *_mocks: MagicMock) -> None:
        self._post(self._payload())
        extra = [{"product_id": self.extra.pk, "quantity": 1}]
        without = self._post(self._payload(gift_code="", payment_method="cod", lines=extra))
        self.assertEqual(without.status_code, 409)
        self.assertNotIn("order_number", without.json())
        other, _ = issue_signup_gift(self.tenant, self.grant.campaign_id, "noor@example.com")
        mismatch = self._post(self._payload(gift_code=other.code))
        self.assertEqual(mismatch.status_code, 409)
        self.assertEqual(mismatch.json(), {"error": GIFT_REPLAY_MISMATCH})

    def test_replay_with_recurring_intent_is_refused(self, *_mocks: MagicMock) -> None:
        self._post(self._payload())
        intent = {"frequency": "weekly", "start_date": (self.pickup_date + timedelta(days=7))}
        response = self._post(
            self._payload(recurring_intent={**intent, "start_date": str(intent["start_date"])})
        )
        self.assertEqual(response.status_code, 400)


class GiftReplayServiceTests(GiftCheckoutBase):
    def _gift_order(self) -> Order:
        order, _token = self._create([], payment_method="", idempotency_key=KEY_1)
        return order

    def test_recurring_replay_and_direct_save_on_gift_order_fail(self) -> None:
        order = self._gift_order()
        credential = GiftCredential(code=self.grant.code)
        refusal = gift_replay_refusal(order, credential, recurring=True)
        self.assertEqual(refusal, (GIFT_NO_RECURRING, 400))
        with self.assertRaises(CheckoutValidationError):
            replay_webshop_order(
                self.tenant, KEY_1, recurring_intent={"frequency": "weekly"}, gift=credential
            )
        with self.assertRaisesMessage(CheckoutIntentValidationError, GIFT_NO_RECURRING):
            save_checkout_intent(
                tenant=self.tenant,
                source_order=order,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=self.pickup_date + timedelta(days=7),
                actor_user=None,
            )

    def test_normal_order_replay_without_gift_is_unchanged(self) -> None:
        from orders.services.order_create import OrderLineInput

        line = OrderLineInput(product_id=self.extra.pk, quantity=1)
        order, _token = self._create([line], gift=None, idempotency_key=KEY_2)
        self.assertIsNone(gift_replay_refusal(order, GiftCredential(), recurring=True))

    def test_replay_settles_pending_zero_gift_order(self) -> None:
        order = self._gift_order()
        self.assertEqual(order.status, "pending")
        result = replay_webshop_order(self.tenant, KEY_1, gift=GiftCredential(code=self.grant.code))
        assert result is not None
        self.assertEqual(Order.objects.get(pk=order.pk).status, "processing")
        settle_replayed_gift_order(order)  # idempotent

    def test_cancel_keeps_code_bound_and_blocks_second_gift_order(self) -> None:
        order = self._gift_order()
        OrderStatusService().transition(order, "cancelled", via="system", reason="test")
        with self.assertRaisesMessage(ValueError, GIFT_USED):
            self._create([])
        self.assertEqual(GiftGrant.objects.get(pk=self.grant.pk).order_id, order.pk)
        self.assertEqual(Order.objects.count(), 1)


class GiftSafetyNetTests(GiftCheckoutBase):
    def test_reorder_skips_gift_line_and_keeps_paid_extras(self) -> None:
        from orders.services.order_create import OrderLineInput

        order, _token = self._create([OrderLineInput(product_id=self.extra.pk, quantity=2)])
        items, skipped = build_cart_items_from_order(order)
        self.assertEqual([item["product_id"] for item in items], [self.extra.pk])
        self.assertEqual(items[0]["quantity"], 2)
        self.assertEqual(skipped, 0)

    def test_split_of_gift_order_is_refused(self) -> None:
        order, _token = self._create([])
        result = OrderSplitService().validate_split_allocation(order, 2, {})
        self.assertFalse(result["valid"])
        self.assertIn("cadeau", result["errors"][0])
        self.assertEqual(order.total, Decimal("0.00"))
