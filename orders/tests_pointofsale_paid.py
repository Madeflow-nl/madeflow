"""Tests voor is_paid / packing_slip_payment_text met pointofsale (A4).

Payment-records-leidend: een via de pinterminal (pointofsale) betaalde order leest
overal als betaald, zonder ``order.payment_method`` te muteren. Alle bestaande
methodes (contant/pin/mollie/on_account/cod/split) blijven ongewijzigd.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from payments.models import Payment


class PointofsalePaidTests(MadeFlowTestCase):
    """is_paid + packing_slip_payment_text erkennen een betaalde pointofsale-Payment."""

    def _order(self, *, payment_method: str = "cod", total: str = "6.00") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            payment_method=payment_method,
            fulfilment_type="pickup",
            order_date=timezone.now(),
            production_date=date(2026, 7, 6),
            total=Decimal(total),
        )

    def _pay(self, order: Order, *, method: str, status: str = "paid") -> Payment:
        return Payment.objects.create(
            order=order,
            method=method,
            amount=order.total,
            status=status,
            paid_at=timezone.now() if status == "paid" else None,
        )

    def test_pointofsale_paid_cod_afhaal_leest_betaald(self) -> None:
        """cod-afhaal met een betaalde pointofsale-Payment: is_paid True, pakbon Betaald."""
        order = self._order(payment_method="cod")
        self._pay(order, method="pointofsale")
        self.assertTrue(order.is_paid)
        self.assertEqual(order.packing_slip_payment_text, "Betaald")
        # payment_method blijft ongemoeid (ontwerpkeuze 1).
        self.assertEqual(order.payment_method, "cod")

    def test_cod_zonder_betaling_blijft_onbetaald(self) -> None:
        """Misbruik: cod zonder betaalde Payment leest NIET als betaald."""
        order = self._order(payment_method="cod")
        self.assertFalse(order.is_paid)
        self.assertEqual(order.packing_slip_payment_text, "Te voldoen bij afhalen")

    def test_pending_pointofsale_nog_niet_betaald(self) -> None:
        """Een pending (nog niet betaalde) pointofsale-Payment telt niet als betaald."""
        order = self._order(payment_method="cod")
        self._pay(order, method="pointofsale", status="pending")
        self.assertFalse(order.is_paid)
        self.assertEqual(order.packing_slip_payment_text, "Te voldoen bij afhalen")

    def test_bestaande_methodes_ongewijzigd(self) -> None:
        """contant/pin/mollie/on_account/cod houden hun bestaande is_paid-semantiek."""
        self.assertTrue(self._order(payment_method="contant").is_paid)
        self.assertTrue(self._order(payment_method="pin").is_paid)
        self.assertFalse(self._order(payment_method="on_account").is_paid)
        self.assertFalse(self._order(payment_method="cod").is_paid)

        mollie_unpaid = self._order(payment_method="mollie")
        self.assertFalse(mollie_unpaid.is_paid)
        mollie_paid = self._order(payment_method="mollie")
        self._pay(mollie_paid, method="mollie")
        self.assertTrue(mollie_paid.is_paid)

    def test_split_parent_ongewijzigd(self) -> None:
        """Een kind van een betaalde split blijft betaald (via de moeder-order)."""
        order = self._order(payment_method="cod")
        order.paid_via_split_parent = True
        order.save(update_fields=["paid_via_split_parent"])
        self.assertTrue(order.is_paid)
        self.assertEqual(order.packing_slip_payment_text, "Betaald via samengestelde bestelling")
