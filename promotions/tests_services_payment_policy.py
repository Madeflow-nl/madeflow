"""Fail-closed betalen: een order met sats-korting betaalt alleen met bitcoin.

Retry-pagina biedt dan alleen bitcoin (nooit de Mollie-terugval), de kassa weigert contant en
pin. Euro- en procentkorting en orders zonder code houden alle betaalmethodes. Alle node-calls
zijn gemockt.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order
from payments.counter_payment_service import (
    SATS_ORDER_BITCOIN_ONLY,
    CounterPaymentError,
    record_counter_delta_payment,
    record_counter_payment,
    record_counter_split_payment,
)
from payments.models import Payment, TenantPaymentSettings
from promotions.models import PromoCode, PromoRedemption
from promotions.services.policy import order_has_promo_discount, order_requires_bitcoin

_BTC_SERVICE = "shop.views.status.BtcpayService"
_MOLLIE_SERVICE = "shop.views.status.PaymentService"
_GATE = "pricing.services.bitcoin_gate_open"


class _PolicyOpzet(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = self._order(self.tenant, self.customer)

    def _order(self, tenant: Any, customer: Any, status: str = "failed") -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            order_number=f"SATS-{uuid.uuid4().hex[:6]}",
            order_date=timezone.now(),
            total=Decimal("35.53"),
            total_tax=Decimal("2.93"),
            status=status,
            payment_method="bitcoin",
            tracking_token=uuid.uuid4(),
        )

    def _redeem(
        self, order: Order, kind: str = PromoCode.KIND_SATS, **extra: Any
    ) -> PromoRedemption:
        options: dict[str, dict[str, Any]] = {
            PromoCode.KIND_SATS: {"discount_sats": 2100},
            PromoCode.KIND_EUR: {"discount_amount": Decimal("2.10")},
            PromoCode.KIND_PCT: {"discount_percentage": Decimal("5")},
        }
        fields = options[kind]
        promo = PromoCode.objects.create(
            tenant=order.tenant,
            code=f"CODE{kind.upper()}{uuid.uuid4().hex[:4]}",
            kind=kind,
            min_amount_incl=Decimal("0"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
            **fields,
        )
        return PromoRedemption.objects.create(
            tenant=order.tenant,
            promo=promo,
            order=order,
            email="anne@example.com",
            discount_incl=Decimal("1.87"),
            discount_sats=fields.get("discount_sats"),
            btc_eur_rate=Decimal("89123.45") if kind == PromoCode.KIND_SATS else None,
            **extra,
        )

    def _enable_bitcoin(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()
        self.price_category.allowed_payment_methods = ["mollie", "bitcoin"]
        self.price_category.save(update_fields=["allowed_payment_methods"])


class PolicyServiceTests(_PolicyOpzet):
    def test_sats_order_requires_bitcoin_until_bitcoin_is_paid(self) -> None:
        self._redeem(self.order)
        self.assertTrue(order_requires_bitcoin(self.order))
        self.assertTrue(order_has_promo_discount(self.order))
        Payment.objects.create(
            order=self.order, method="bitcoin", amount=Decimal("35.53"), status="paid"
        )
        self.assertFalse(order_requires_bitcoin(self.order))

    def test_euro_and_percentage_do_not_require_bitcoin(self) -> None:
        for kind in (PromoCode.KIND_EUR, PromoCode.KIND_PCT):
            with self.subTest(kind=kind):
                order = self._order(self.tenant, self.customer)
                self._redeem(order, kind)
                self.assertFalse(order_requires_bitcoin(order))
                self.assertTrue(order_has_promo_discount(order))

    def test_released_redemption_no_longer_blocks(self) -> None:
        self._redeem(self.order, released_at=timezone.now())
        self.assertFalse(order_requires_bitcoin(self.order))
        self.assertFalse(order_has_promo_discount(self.order))

    def test_order_without_code_and_other_tenant_are_free(self) -> None:
        other = self._order(self.other_tenant, self.other_customer)
        self._redeem(other)
        self.assertFalse(order_requires_bitcoin(self.order))
        self.assertTrue(order_requires_bitcoin(other))


class RetrySatsOrderTests(_PolicyOpzet):
    def setUp(self) -> None:
        super().setUp()
        token = self.order.tracking_token
        self.retry_url = f"/betaling/opnieuw/{token}/"
        self.failed_url = f"/betaling/mislukt/{token}/"

    def _post(self, data: dict[str, str]) -> Any:
        return self.client.post(self.retry_url, data, HTTP_HOST=self.TENANT_DOMAIN)

    @patch(_GATE, return_value=True)
    @patch(_MOLLIE_SERVICE)
    def test_sats_order_refuses_mollie_and_the_empty_fallback(
        self, mollie: MagicMock, _gate: MagicMock
    ) -> None:
        self._enable_bitcoin()
        self._redeem(self.order)
        for data in ({"method": "mollie"}, {}):
            with self.subTest(data=data):
                resp = self._post(data)
                self.assertEqual(resp.status_code, 400)
        mollie.return_value.create_payment.assert_not_called()

    @patch(_GATE, return_value=True)
    @patch(_BTC_SERVICE)
    def test_sats_order_pays_with_bitcoin(self, btc: MagicMock, _gate: MagicMock) -> None:
        self._enable_bitcoin()
        self._redeem(self.order)
        btc.return_value.create_invoice.return_value = (
            MagicMock(),
            "https://btcpay.example.nl/i/a",
        )
        resp = self._post({"method": "bitcoin"})
        self.assertEqual(resp.status_code, 200)
        btc.return_value.create_invoice.assert_called_once()

    @patch(_GATE, return_value=True)
    def test_failed_page_shows_only_bitcoin(self, _gate: MagicMock) -> None:
        self._enable_bitcoin()
        self._redeem(self.order)
        resp = self.client.get(self.failed_url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertContains(resp, 'name="method" value="bitcoin"')
        self.assertNotContains(resp, 'name="method" value="mollie"')
        self.assertContains(resp, "kan alleen met bitcoin betaald worden")

    @patch(_GATE, return_value=True)
    def test_bitcoin_only_category_without_code_shows_no_discount_claim(
        self, _gate: MagicMock
    ) -> None:
        """Koude blik 17 nov (8): "alleen bitcoin" door de prijscategorie is geen korting."""
        self._enable_bitcoin()
        self.price_category.allowed_payment_methods = ["bitcoin"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        resp = self.client.get(self.failed_url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertContains(resp, 'name="method" value="bitcoin"')
        self.assertNotContains(resp, "bitcoin-korting")
        resp = self._post({"method": "mollie"})
        self.assertEqual(resp.status_code, 400)
        self.assertNotContains(resp, "bitcoin-korting", status_code=400)

    @patch(_GATE, return_value=False)
    @patch(_MOLLIE_SERVICE)
    def test_gate_closed_gives_no_mollie_fallback(
        self, mollie: MagicMock, _gate: MagicMock
    ) -> None:
        self._enable_bitcoin()
        self._redeem(self.order)
        self.assertEqual(self._post({"method": "mollie"}).status_code, 400)
        mollie.return_value.create_payment.assert_not_called()
        resp = self.client.get(self.failed_url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertNotContains(resp, 'name="method"')
        self.assertContains(resp, "Betalen met bitcoin kan nu even niet")

    @patch(_GATE, return_value=True)
    @patch(_MOLLIE_SERVICE)
    def test_euro_order_keeps_ideal(self, mollie: MagicMock, _gate: MagicMock) -> None:
        self._enable_bitcoin()
        self._redeem(self.order, PromoCode.KIND_EUR)
        mollie.return_value.create_payment.return_value = (MagicMock(), "https://mollie.test/x")
        self.assertEqual(self._post({"method": "mollie"}).status_code, 200)
        resp = self.client.get(self.failed_url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertContains(resp, 'name="method" value="mollie"')
        self.assertContains(resp, 'name="method" value="bitcoin"')


class CounterSatsOrderTests(_PolicyOpzet):
    def setUp(self) -> None:
        super().setUp()
        # Een onbetaalde sats-order staat op pending: de activeringsguard laat hem pas door na
        # betaling (of bij EUR 0). Daarna geldt de grendel niet meer (koude blik 17 nov, 7).
        self.order.status = "pending"
        self.order.save(update_fields=["status"])

    def test_cash_and_pin_refused_without_payment(self) -> None:
        self._redeem(self.order)
        calls: tuple[Callable[[str], Payment], ...] = (
            lambda m: record_counter_payment(order=self.order, method=m, amount=self.order.total),
            lambda m: record_counter_delta_payment(
                order=self.order, method=m, amount=self.order.total
            ),
            lambda m: record_counter_split_payment(order=self.order, method=m, amount=Decimal("5")),
        )
        for method in ("contant", "pin"):
            for call in calls:
                with (
                    self.subTest(method=method),
                    self.assertRaisesMessage(CounterPaymentError, SATS_ORDER_BITCOIN_ONLY),
                ):
                    call(method)
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    def test_upsell_rest_after_bitcoin_payment_is_allowed(self) -> None:
        self._redeem(self.order)
        Payment.objects.create(
            order=self.order, method="bitcoin", amount=Decimal("30.00"), status="paid"
        )
        payment = record_counter_delta_payment(
            order=self.order, method="contant", amount=Decimal("5.53")
        )
        self.assertEqual(payment.method, "contant")

    def test_euro_and_released_sats_orders_pay_cash(self) -> None:
        self._redeem(self.order, PromoCode.KIND_EUR)
        record_counter_payment(order=self.order, method="contant", amount=self.order.total)
        released = self._order(self.tenant, self.customer, status="ready_pickup")
        self._redeem(released, released_at=timezone.now())
        record_counter_payment(order=released, method="pin", amount=released.total)
        self.assertEqual(Payment.objects.filter(status="paid").count(), 2)


class KassaBitcoinRouteTests(_PolicyOpzet):
    @patch("payments.services_btcpay.BtcpayService.lightning_payment_details")
    @patch("payments.services_btcpay.BtcpayService.create_invoice")
    def test_bitcoin_pickup_route_still_works(self, create: MagicMock, link: MagicMock) -> None:
        from kassa.services.bitcoin_sale import start_bitcoin_for_pickup
        from orders.models import PickupLocation

        self._enable_bitcoin()
        location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel", type="shop")
        self.order.status = "ready_pickup"
        self.order.fulfilment_type = "pickup"
        self.order.pickup_location = location
        self.order.pickup_date = timezone.localdate()
        self.order.save()
        self._redeem(self.order)

        def fake_invoice(order: Order, **kwargs: Any) -> tuple[Payment, str]:
            payment = Payment.objects.create(
                order=order,
                method="bitcoin",
                amount=kwargs["amount"],
                status="pending",
                btcpay_invoice_id="BTC-SATS-1",
            )
            return payment, "https://btcpay.example.nl/i/x"

        create.side_effect = fake_invoice
        link.return_value = ("lightning:lnbc1", Decimal("89123.45"))
        start_bitcoin_for_pickup(
            tenant=self.tenant, order_id=self.order.pk, redirect_url="https://kassa.test/b/"
        )
        create.assert_called_once()
        self.assertEqual(create.call_args.kwargs["amount"], Decimal("35.53"))
