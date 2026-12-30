"""Tests voor de webhook-afronding van kassa-afhaal (finalize_kassa_pickup_after_payment).

Bewaakt de A3-beslissing: een kassa-afhaal die nu betaald is rondt op ``completed``
af langs twee sporen (marker OF een volledig via de pinterminal voldane order), maar
online-vooruitbetaalde afhaal en toonbankverkoop blijven buiten schot (KRS-2026-0748).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.order_creation_flow import finalize_kassa_pickup_after_payment
from payments.models import Payment
from payments.services_terminal import POS_METHOD


class FinalizeKassaPickupTests(MadeFlowTestCase):
    """Tests voor finalize_kassa_pickup_after_payment()."""

    def _pickup_order(
        self,
        *,
        status: str = "ready_pickup",
        payment_method: str = "cod",
        fulfilment_type: str = "pickup",
        marker: bool = False,
        total: str = "6.00",
    ) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method=payment_method,
            fulfilment_type=fulfilment_type,
            order_date=timezone.now(),
            production_date=date(2026, 7, 6),
            total=Decimal(total),
            kassa_settle_on_payment=marker,
        )

    def _paid_payment(self, order: Order, method: str, amount: str = "6.00") -> Payment:
        return Payment.objects.create(
            order=order,
            method=method,
            amount=Decimal(amount),
            status="paid",
            paid_at=timezone.now(),
        )

    def test_pos_afhaal_rondt_af_ook_met_marker_false(self) -> None:
        """Vangnet: een volledig via de pinterminal voldane afhaal gaat naar completed,
        ook al staat de marker (om welke reden ook) False."""
        order = self._pickup_order(marker=False)
        self._paid_payment(order, POS_METHOD)
        self.assertEqual(order.outstanding_balance, Decimal("0.00"))

        finalized = finalize_kassa_pickup_after_payment(order)

        self.assertTrue(finalized)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    def test_marker_true_rondt_af(self) -> None:
        """Het marker-spoor blijft leidend: marker True -> completed (niet-POS-afhaal)."""
        order = self._pickup_order(marker=True)

        finalized = finalize_kassa_pickup_after_payment(order)

        self.assertTrue(finalized)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertFalse(order.kassa_settle_on_payment)  # marker gewist na afronding

    def test_online_prepay_afhaal_rondt_niet_af(self) -> None:
        """Tripwire: online-vooruitbetaalde afhaal (mollie) mag NIET auto-afhalen; geen
        pointofsale-betaling -> geen vangnet, de klant is er nog niet."""
        order = self._pickup_order(status="processing", payment_method="mollie", marker=False)
        self._paid_payment(order, "mollie")
        self.assertEqual(order.outstanding_balance, Decimal("0.00"))

        finalized = finalize_kassa_pickup_after_payment(order)

        self.assertFalse(finalized)
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    def test_counter_pos_betaling_niet_als_afhaal_afgerond(self) -> None:
        """Toonbankverkoop (counter) met een pointofsale-betaling is geen afhaal: het
        vangnet laat 'm ongemoeid (de webhook doet de counter-afronding zelf)."""
        order = self._pickup_order(status="processing", fulfilment_type="counter")
        self._paid_payment(order, POS_METHOD)

        finalized = finalize_kassa_pickup_after_payment(order)

        self.assertFalse(finalized)
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    def test_al_afgeronde_order_is_noop(self) -> None:
        """Idempotent: een order die al voorbij de matrix staat wordt niet nogmaals
        afgerond (herhaalde webhook)."""
        order = self._pickup_order(status="completed", marker=True)
        self._paid_payment(order, POS_METHOD)

        finalized = finalize_kassa_pickup_after_payment(order)

        self.assertFalse(finalized)
