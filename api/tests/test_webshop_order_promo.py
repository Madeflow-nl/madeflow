"""Checkout-API met actiecode: buitendeur in de serializer, verzilveren in de service."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.utils import timezone

from api.serializers.webshop_order import OrderCreateSerializer
from api.tests._base import OrderCreateEndpointTestBase
from orders.models import Order
from products.models import Product, ProductPrice
from promotions.models import PromoCode, PromoRedemption
from promotions.services.checkout import PROMO_NO_RECURRING
from promotions.services.quote import PROMO_UNKNOWN, PROMO_USED
from promotions.services.redemption import PROMO_NOT_WITH_GIFT


class PromoCheckoutBase(OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        # Brood kost 5,00 excl. bij 9% = 5,45 incl.; tien stuks = 54,50.
        self.reward = Product.objects.create(
            tenant=self.tenant, name="Tarwebloem", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.reward, category=self.retail, price=Decimal("12.16")
        )
        self.promo = PromoCode.objects.create(
            tenant=self.tenant,
            code="GRAANBROEDERS5",
            reward_product=self.reward,
            min_amount_incl=Decimal("50.00"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=60),
            is_active=True,
        )

    def _data(self, code: str = "GRAANBROEDERS5", quantity: int = 10) -> dict[str, Any]:
        data = self._pickup_order_data()
        data["lines"] = [{"product_id": self.product.pk, "quantity": quantity}]
        data["promo_code"] = code
        return data

    def _post(self, data: dict[str, Any]) -> Any:
        return self.client.post("/api/orders/", data, format="json")


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class PromoCheckoutTests(PromoCheckoutBase):
    def test_valid_code_adds_free_line(self, _t: MagicMock) -> None:
        response = self._post(self._data(" graanbroeders-5 "))
        self.assertEqual(response.status_code, 201, response.json())
        order = Order.objects.get(pk=response.json()["order_id"])
        gratis = order.lines.get(product=self.reward)
        self.assertEqual((gratis.quantity, gratis.total_price), (1, Decimal("0.00")))
        self.assertTrue(PromoRedemption.objects.filter(order=order).exists())
        self.assertEqual(order.total, Decimal("54.50"))

    def test_below_threshold_order_without_gift(self, _t: MagicMock) -> None:
        response = self._post(self._data(quantity=9))
        self.assertEqual(response.status_code, 201, response.json())
        order = Order.objects.get(pk=response.json()["order_id"])
        self.assertFalse(order.lines.filter(product=self.reward).exists())

    def test_same_email_second_time_is_refused_without_order(self, _t: MagicMock) -> None:
        self.assertEqual(self._post(self._data()).status_code, 201)
        before = Order.objects.count()
        data = self._data()
        data["customer_email"] = "TEST@example.com"
        response = self._post(data)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], PROMO_USED)
        self.assertEqual(Order.objects.count(), before)

    def test_flag_off_gives_unknown(self, _t: MagicMock) -> None:
        self.tenant.promo_codes_enabled = False
        self.tenant.save(update_fields=["promo_codes_enabled"])
        response = self._post(self._data())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], PROMO_UNKNOWN)
        self.assertFalse(Order.objects.exists())

    def test_too_long_or_punctuation_is_refused_at_the_door(self, _t: MagicMock) -> None:
        for code in ("X" * 41, "GRAAN!5", "A" * 33):
            with self.subTest(code=code):
                response = self._post(self._data(code))
                self.assertEqual(response.status_code, 400)
                self.assertIn("promo_code", response.json())

    def test_promo_with_gift_code_is_refused(self, _t: MagicMock) -> None:
        data = self._data()
        data["gift_code"] = "ABCD1234"
        response = self._post(data)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["promo_code"], [PROMO_NOT_WITH_GIFT])

    def test_replay_with_same_key_redeems_once(self, _t: MagicMock) -> None:
        data = self._data()
        data["idempotency_key"] = str(uuid4())
        self.assertEqual(self._post(data).status_code, 201)
        self.assertEqual(self._post(data).status_code, 200)
        self.assertEqual(PromoRedemption.objects.count(), 1)

    def test_empty_code_is_a_normal_order(self, _t: MagicMock) -> None:
        response = self._post(self._data(""))
        self.assertEqual(response.status_code, 201)
        self.assertFalse(PromoRedemption.objects.exists())


class PromoSerializerTests(PromoCheckoutBase):
    def test_recurring_is_refused(self) -> None:
        data = self._data()
        data["recurring_intent"] = {
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": (timezone.localdate() + timedelta(days=30)).isoformat(),
            "payment_method": "",
        }
        serializer = OrderCreateSerializer(data=data)
        self.assertFalse(serializer.is_valid())
        self.assertEqual(serializer.errors["promo_code"], [PROMO_NO_RECURRING])

    def test_code_is_normalized(self) -> None:
        serializer = OrderCreateSerializer(data=self._data(" graanbroeders 5 "))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["promo_code"], "GRAANBROEDERS5")


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class PromoOnlyCheckoutTests(PromoCheckoutBase):
    """De deeplink: alleen het cadeau, afhalen, € 0 zonder betaalstap (besluit 2a)."""

    def setUp(self) -> None:
        super().setUp()
        PromoCode.objects.filter(pk=self.promo.pk).update(min_amount_incl=Decimal("0"))

    def _only(self, code: str = "GRAANBROEDERS5") -> dict[str, Any]:
        data = self._data(code)
        data["lines"] = []
        data["payment_method"] = "mollie"  # meegestuurd, maar genegeerd
        return data

    @patch("orders.services.order_status.OrderStatusService._send_processing_emails")
    @patch("orders.services.webshop_checkout.PaymentService")
    def test_only_the_gift_is_free_processing_with_mail(
        self, payment: MagicMock, send_mail: MagicMock, _t: Any
    ) -> None:
        from payments.models import Payment

        response = self._post(self._only())
        self.assertEqual(response.status_code, 201, response.json())
        order = Order.objects.get(pk=response.json()["order_id"])
        self.assertEqual((order.status, order.total, order.payment_method), ("processing", 0, ""))
        line = order.lines.get()
        self.assertEqual((line.product_id, line.total_price), (self.reward.pk, Decimal("0.00")))
        self.assertTrue(PromoRedemption.objects.filter(order=order).exists())
        self.assertIsNone(response.json().get("checkout_url"))
        payment.assert_not_called()
        self.assertFalse(Payment.objects.filter(order=order).exists())
        send_mail.assert_called_once()  # bevestigingsmail via de processing-transitie

    def test_only_the_gift_is_not_a_digital_or_counter_order(self, _t: MagicMock) -> None:
        # Koude blik 15 okt (4): geen stille verzilvering via recepten of toonbank.
        for fulfilment in ("digital", "counter"):
            with self.subTest(fulfilment=fulfilment):
                data = self._only()
                data["fulfilment_type"] = fulfilment
                response = self._post(data)
                self.assertEqual(response.status_code, 400)
                # digital: lege regels geweigerd; counter: het besteltype zelf geweigerd.
                self.assertTrue({"lines", "fulfilment_type"} & set(response.json()))
        self.assertFalse(PromoRedemption.objects.exists())

    def test_minimum_order_amount_does_not_apply(self, _t: MagicMock) -> None:
        self.tenant.minimum_order_amount = Decimal("20.00")
        self.tenant.save(update_fields=["minimum_order_amount"])
        response = self._post(self._only())
        self.assertEqual(response.status_code, 201, response.json())

    def test_without_code_still_needs_a_product(self, _t: MagicMock) -> None:
        response = self._post(self._only(code=""))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["lines"], ["Voeg minstens één product toe."])
        self.assertFalse(Order.objects.exists())

    def test_code_with_threshold_needs_a_product(self, _t: MagicMock) -> None:
        PromoCode.objects.filter(pk=self.promo.pk).update(min_amount_incl=Decimal("50"))
        response = self._post(self._only())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["lines"], ["Voeg minstens één product toe."])
        self.assertFalse(Order.objects.exists())

    def test_unknown_code_without_products_is_refused(self, _t: MagicMock) -> None:
        response = self._post(self._only(code="BESTAATNIET"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["promo_code"], [PROMO_UNKNOWN])
        self.assertFalse(Order.objects.exists())

    def test_second_time_same_email_is_refused(self, _t: MagicMock) -> None:
        self.assertEqual(self._post(self._only()).status_code, 201)
        response = self._post(self._only())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], PROMO_USED)

    def test_with_paid_lines_it_is_a_normal_order(self, _t: MagicMock) -> None:
        response = self._post(self._data(quantity=1))
        self.assertEqual(response.status_code, 201, response.json())
        order = Order.objects.get(pk=response.json()["order_id"])
        self.assertEqual(order.payment_method, "cod")
        self.assertEqual(order.lines.count(), 2)  # brood + cadeau (drempel 0)
        self.assertGreater(order.total, 0)


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class PromoMaximumPostCheckoutTests(PromoCheckoutBase):
    """Buitendeur: op bij maximum, bezorgen alleen met Ook per post (vangnet: redeem)."""

    def test_maximum_reached_is_refused_at_the_door(self, _t: MagicMock) -> None:
        from promotions.services.quote import PROMO_MAX_REACHED

        PromoCode.objects.filter(pk=self.promo.pk).update(max_uses=1)
        self.assertEqual(self._post(self._data()).status_code, 201)
        data = self._data()
        data["customer_email"] = "ander@example.com"
        response = self._post(data)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["promo_code"], [PROMO_MAX_REACHED])
        self.assertEqual(PromoRedemption.objects.count(), 1)

    def test_delivery_without_allows_post_is_refused_at_the_door(self, _t: MagicMock) -> None:
        from promotions.services.redemption import PROMO_PICKUP_ONLY

        PromoCode.objects.filter(pk=self.promo.pk).update(allows_post=False)
        data = self._delivery_order_data()
        data["lines"] = [{"product_id": self.product.pk, "quantity": 10}]
        data["promo_code"] = "GRAANBROEDERS5"
        response = self._post(data)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["promo_code"], [PROMO_PICKUP_ONLY])
        self.assertFalse(Order.objects.exists())

    def test_only_gift_by_delivery_needs_a_payment_method(self, _t: MagicMock) -> None:
        PromoCode.objects.filter(pk=self.promo.pk).update(min_amount_incl=Decimal("0"))
        data = self._delivery_order_data()
        data["lines"] = []
        data["promo_code"] = "GRAANBROEDERS5"
        data["payment_method"] = ""
        response = self._post(data)
        self.assertEqual(response.status_code, 400)
        self.assertIn("payment_method", response.json())
