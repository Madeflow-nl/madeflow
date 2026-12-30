"""Tests: een met bitcoin betaalde order leest overal als betaald.

``payment_method="bitcoin"` ontbrak in ``Order.is_paid`` en in
``packing_slip_payment_text``, waardoor een via BTCPay afgerekende order in de
orderlijst (kassa + backoffice) "Nog te betalen" toonde en op de pakbon
"Onbekend", terwijl het orderdetail (dat de Payment-records zelf leest) wel
"Betaald via Bitcoin" liet zien.

Bitcoin is Payment-leidend: alleen een settled BTCPay-betaling telt. Een
verlopen of nog openstaande invoice laat de order onbetaald (het retry-pad),
bewust anders dan Mollie.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.tests_order_list import OrderListTestBase
from payments.models import Payment


class BitcoinPaidPropertiesTests(MadeFlowTestCase):
    """is_paid + packing_slip_payment_text erkennen een settled bitcoin-betaling."""

    def _order(self, *, payment_method: str = "bitcoin", total: str = "6.00") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method=payment_method,
            fulfilment_type="pickup",
            order_date=timezone.now(),
            production_date=date(2026, 7, 6),
            total=Decimal(total),
        )

    def _pay(self, order: Order, *, status: str = "paid", amount: str | None = None) -> Payment:
        return Payment.objects.create(
            order=order,
            method="bitcoin",
            amount=Decimal(amount) if amount else order.total,
            status=status,
            btcpay_invoice_id=f"btcpay-{order.pk}-{status}",
            paid_at=timezone.now() if status == "paid" else None,
        )

    def test_settled_bitcoin_order_leest_betaald(self) -> None:
        """Bitcoin met een paid Payment: is_paid True en pakbon "Betaald"."""
        order = self._order()
        self._pay(order)
        self.assertTrue(order.is_paid)
        self.assertEqual(order.packing_slip_payment_text, "Betaald")

    def test_bitcoin_zonder_betaling_is_niet_betaald(self) -> None:
        """Zonder Payment blijft de order onbetaald (geen "Onbekend" meer)."""
        order = self._order()
        self.assertFalse(order.is_paid)
        self.assertEqual(order.packing_slip_payment_text, "Nog niet betaald")

    def test_verlopen_bitcoin_invoice_blijft_onbetaald(self) -> None:
        """Een expired BTCPay-invoice telt niet als betaling (retry-pad)."""
        order = self._order()
        self._pay(order, status="expired")
        self.assertFalse(order.is_paid)
        self.assertEqual(order.packing_slip_payment_text, "Nog niet betaald")

    def test_pending_bitcoin_invoice_blijft_onbetaald(self) -> None:
        """Een nog openstaande invoice (klant heeft de QR nog niet betaald)."""
        order = self._order()
        self._pay(order, status="pending")
        self.assertFalse(order.is_paid)
        self.assertEqual(order.packing_slip_payment_text, "Nog niet betaald")

    def test_bitcoin_met_restbedrag_toont_verschil(self) -> None:
        """Aan de balie opgehoogd: pakbon toont het bij te betalen bedrag."""
        order = self._order(total="15.00")
        self._pay(order, amount="10.00")
        self.assertTrue(order.is_paid)
        self.assertEqual(order.packing_slip_payment_text, "Betaald — €5.00 bij te betalen")
        self.assertEqual(order.outstanding_balance, Decimal("5.00"))


class BitcoinOrderListBadgeTests(OrderListTestBase):
    """De zichtbare klacht: de betaal-badge in de orderlijst (kassa + backoffice)."""

    def test_betaalde_bitcoin_order_krijgt_betaald_badge(self) -> None:
        order = self._create_order(payment_method="bitcoin")
        Payment.objects.create(
            order=order,
            method="bitcoin",
            amount=order.total,
            status="paid",
            btcpay_invoice_id=f"btcpay-list-{order.pk}",
            paid_at=timezone.now(),
        )

        item = {row["id"]: row for row in self._api_get({"show_all": "true"})["items"]}[order.id]

        self.assertTrue(item["payment_paid"])
        self.assertEqual(item["payment_label"], "Betaald")
        self.assertEqual(item["payment_badge"], "success")

    def test_onbetaalde_bitcoin_order_blijft_nog_te_betalen(self) -> None:
        order = self._create_order(payment_method="bitcoin")

        item = {row["id"]: row for row in self._api_get({"show_all": "true"})["items"]}[order.id]

        self.assertFalse(item["payment_paid"])
        self.assertEqual(item["payment_label"], "Nog te betalen")
