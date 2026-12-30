"""Centrale grendel: geen enkel niet-bitcoin-betaalpad voldoet een order met sats-korting.

Koude blik 17 nov 2026 (bevinding 1): de afhaal-QR en de afhaal-pin aan de kassa keken niet naar
``order_requires_bitcoin``. Nu weigeren ook ``PaymentService.create_payment`` (elke Mollie-
betaling), ``create_pos_payment`` (elke terminalbetaling) en de order-betaallink. De
bitcoin-kassaroute blijft open (``tests_services_payment_policy``). Mollie is gemockt.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import override_settings

from kassa.services.pickup import PickupSettleError, start_pin_for_pickup, start_qr_for_pickup
from orders.models import Order
from orders.services.order_creation_flow import settle_zero_amount_order
from orders.services.order_payment_link import create_order_payment_link
from payments.counter_payment_service import CounterPaymentError, record_counter_payment
from payments.models import Payment
from payments.services import PaymentService
from payments.services_terminal import PosPaymentError, create_pos_payment
from promotions.models import PromoCode
from promotions.services.policy import (
    SATS_ORDER_BITCOIN_ONLY,
    SatsOrderBitcoinOnly,
    order_requires_bitcoin,
    refuse_non_bitcoin_payment,
)
from promotions.tests_services_payment_policy import _PolicyOpzet

_MOLLIE = "payments.services.MollieClient"


@override_settings(MOLLIE_API_KEY="test_mock_key")
class NonBitcoinPathsRefuseSatsOrderTests(_PolicyOpzet):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order.status = "pending"
        self.order.fulfilment_type = "pickup"
        self.order.save(update_fields=["status", "fulfilment_type"])
        self._redeem(self.order)

    def _assert_untouched(self) -> None:
        self.order.refresh_from_db()
        self.assertFalse(Payment.objects.filter(order=self.order).exists())
        self.assertFalse(self.order.kassa_settle_on_payment)

    def test_guard_raises_only_for_unpaid_sats_order(self) -> None:
        with self.assertRaisesMessage(SatsOrderBitcoinOnly, SATS_ORDER_BITCOIN_ONLY):
            refuse_non_bitcoin_payment(self.order)
        euro = self._order(self.tenant, self.customer)
        self._redeem(euro, PromoCode.KIND_EUR)
        refuse_non_bitcoin_payment(euro)

    @patch(_MOLLIE)
    def test_pickup_qr_refused(self, mollie: MagicMock) -> None:
        with self.assertRaisesMessage(PickupSettleError, SATS_ORDER_BITCOIN_ONLY):
            start_qr_for_pickup(
                tenant=self.tenant,
                order_id=self.order.pk,
                redirect_url="https://kassa.test/betaald/",
                webhook_url="https://kassa.test/api/payments/webhook/",
            )
        mollie.return_value.payments.create.assert_not_called()
        self._assert_untouched()

    @patch("payments.services_terminal.create_pos_payment")
    def test_pickup_pin_refused(self, pos: MagicMock) -> None:
        with self.assertRaisesMessage(PickupSettleError, SATS_ORDER_BITCOIN_ONLY):
            start_pin_for_pickup(
                tenant=self.tenant,
                order_id=self.order.pk,
                device=MagicMock(),
                webhook_url="https://kassa.test/api/payments/webhook/",
                idempotency_key=uuid.uuid4(),
            )
        pos.assert_not_called()
        self._assert_untouched()

    @patch(_MOLLIE)
    def test_mollie_payment_refused_before_any_record(self, mollie: MagicMock) -> None:
        with self.assertRaises(SatsOrderBitcoinOnly):
            PaymentService(tenant=self.tenant).create_payment(
                order=self.order,
                redirect_url="https://shop.test/terug/",
                webhook_url="https://shop.test/api/payments/webhook/",
            )
        mollie.return_value.payments.create.assert_not_called()
        self._assert_untouched()

    def test_terminal_payment_refused(self) -> None:
        with self.assertRaisesMessage(PosPaymentError, SATS_ORDER_BITCOIN_ONLY):
            create_pos_payment(
                order=self.order,
                device=MagicMock(),
                webhook_url="https://kassa.test/api/payments/webhook/",
                idempotency_key=uuid.uuid4(),
            )
        self._assert_untouched()

    @patch("mollie.api.client.Client")
    def test_order_payment_link_refused(self, client: MagicMock) -> None:
        self.assertIsNone(create_order_payment_link(self.order))
        client.return_value.payment_links.create.assert_not_called()
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_link_url or "", "")

    def test_backoffice_payment_view_refuses_with_message(self) -> None:
        resp = self.client.get(f"/payments/create/{self.order.pk}/", SERVER_NAME="localhost")
        self.assertEqual(resp.status_code, 302)
        self.assertIn(f"/orders/{self.order.pk}/", resp["Location"])
        self._assert_untouched()

    @patch(_MOLLIE)
    def test_paid_bitcoin_order_may_pay_rest_via_mollie(self, mollie: MagicMock) -> None:
        Payment.objects.create(
            order=self.order, method="bitcoin", amount=Decimal("30.00"), status="paid"
        )
        mollie.return_value.payments.create.return_value = MagicMock(
            id="tr_rest", checkout_url="https://mollie.test/rest"
        )
        payment, _url = PaymentService(tenant=self.tenant).create_payment(
            order=self.order,
            redirect_url="https://shop.test/terug/",
            webhook_url="https://shop.test/api/payments/webhook/",
            amount=Decimal("5.53"),
        )
        self.assertEqual(payment.amount, Decimal("5.53"))


class SettledZeroSatsOrderTests(_PolicyOpzet):
    """Koude blik 17 nov (7): een sats-order van EUR 0 kent nooit een bitcoinbetaling.

    Na de EUR 0-afronding (``settle_zero_amount_order``) is de order voldaan; een restbedrag na
    een upsell aan de kassa mag dan contant, met pin of via QR (tripwire "restbedrag na upsell
    mag"). Zolang hij nog op betaling wacht, blijft de grendel staan.
    """

    def setUp(self) -> None:
        super().setUp()
        Order.objects.filter(pk=self.order.pk).update(
            status="pending", total=Decimal("0.00"), total_tax=Decimal("0.00")
        )
        self.order.refresh_from_db()
        self._redeem(self.order)

    def test_rest_after_zero_settle_may_be_paid_cash(self) -> None:
        self.assertTrue(order_requires_bitcoin(self.order))
        settle_zero_amount_order(self.order)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")
        self.assertFalse(order_requires_bitcoin(self.order))
        # Upsell aan de balie: EUR 4,20 erbij.
        Order.objects.filter(pk=self.order.pk).update(total=Decimal("4.20"))
        self.order.refresh_from_db()
        payment = record_counter_payment(order=self.order, method="contant", amount=Decimal("4.20"))
        self.assertEqual(payment.method, "contant")

    def test_unsettled_zero_order_keeps_the_guard(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(total=Decimal("4.20"))
        with self.assertRaisesMessage(CounterPaymentError, SATS_ORDER_BITCOIN_ONLY):
            record_counter_payment(order=self.order, method="contant", amount=Decimal("4.20"))
