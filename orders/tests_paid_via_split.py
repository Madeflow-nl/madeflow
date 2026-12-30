"""Model-laag-tests voor ``paid_via_split_parent`` (COMMIT_3).

Een split-kind met ``paid_via_split_parent=True`` is volledig voldaan via de
moeder-order (geen eigen Payment-record). De gedeelde betaald-afleiding moet dat
honoreren: ``is_paid`` -> True, ``outstanding_balance`` -> 0, en de
``pending->processing``-guard accepteert het kind zonder Payment. De vlag is
default False, dus een gewone order blijft de bestaande, strengere logica volgen
(fail-closed). ``amount_paid`` (som van Payments) blijft semantisch ongemoeid.
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.order_status import (
    InvalidTransitionError,
    OrderStatusService,
)


class PaidViaSplitParentModelTests(MadeFlowTestCase):
    """De vlag stuurt is_paid / outstanding_balance / de finalize-guard."""

    def _order(
        self,
        *,
        paid_via_split_parent: bool = False,
        payment_method: str = "not_paid",
        status: str = "pending",
        total: str = "5.01",
        split_covered_amount: str | None = None,
    ) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=timezone.now(),
            total=Decimal(total),
            payment_method=payment_method,
            paid_via_split_parent=paid_via_split_parent,
            split_covered_amount=(
                Decimal(split_covered_amount) if split_covered_amount is not None else None
            ),
        )

    def test_paid_via_split_parent_geldt_als_betaald(self) -> None:
        """Vlag=True zonder eigen Payment -> is_paid True (voldaan via moeder)."""
        order = self._order(paid_via_split_parent=True, payment_method="mollie")

        self.assertTrue(order.is_paid)

    def test_paid_via_split_parent_geeft_outstanding_nul(self) -> None:
        """Vlag=True, gedekt == totaal -> openstaand saldo 0, zonder eigen Payment."""
        order = self._order(
            paid_via_split_parent=True,
            payment_method="mollie",
            total="5.01",
            split_covered_amount="5.01",
        )

        self.assertEqual(order.outstanding_balance, Decimal("0"))

    def test_outstanding_toont_restbedrag_na_ophoging(self) -> None:
        """Vlag-kind opgehoogd boven het gedekte bedrag -> restbedrag openstaand."""
        order = self._order(
            paid_via_split_parent=True,
            payment_method="mollie",
            total="7.00",
            split_covered_amount="5.01",
        )

        self.assertEqual(order.outstanding_balance, Decimal("1.99"))
        self.assertTrue(order.is_paid)  # de gedekte hoofdsom blijft betaald

    def test_outstanding_nul_na_inning_restbedrag(self) -> None:
        """Na inning van het restbedrag (eigen delta-Payment) -> saldo weer 0."""
        from payments.models import Payment

        order = self._order(
            paid_via_split_parent=True,
            payment_method="mollie",
            total="7.00",
            split_covered_amount="5.01",
        )
        Payment.objects.create(order=order, method="contant", amount=Decimal("1.99"), status="paid")

        self.assertEqual(order.outstanding_balance, Decimal("0"))

    def test_pending_naar_processing_slaagt_zonder_payment_bij_vlag(self) -> None:
        """Vlag=True laat de finalize-guard slagen zonder Payment-record.

        Een kind dat de mollie-methode van de moeder erft heeft geen eigen
        paid Payment; vóór de vlag blokkeerde de guard die transitie.
        """
        order = self._order(paid_via_split_parent=True, payment_method="mollie")

        result = OrderStatusService().transition(order, "processing", skip_auto_invoice=True)

        self.assertEqual(result.status, "processing")

    def test_zonder_vlag_blijft_not_paid_onbetaald(self) -> None:
        """Spiegel: vlag=False + not_paid -> is_paid False, outstanding == total."""
        order = self._order(paid_via_split_parent=False, payment_method="not_paid")

        self.assertFalse(order.is_paid)
        self.assertEqual(order.outstanding_balance, order.total)

    def test_zonder_vlag_blokkeert_guard_zonder_payment(self) -> None:
        """Spiegel: een mollie-order zonder vlag en zonder Payment faalt de guard."""
        order = self._order(paid_via_split_parent=False, payment_method="mollie")

        with self.assertRaises(InvalidTransitionError):
            OrderStatusService().transition(order, "processing", skip_auto_invoice=True)

    def test_default_false_borgt_gewone_order(self) -> None:
        """Misbruik: een gewone order krijgt de vlag nooit per ongeluk (default False)."""
        order = self._order(payment_method="not_paid")

        self.assertFalse(order.paid_via_split_parent)
        self.assertFalse(order.is_paid)

    def test_vlag_geldt_per_order_geen_lek(self) -> None:
        """De vlag is per-instance: hij lekt niet naar een andere order."""
        betaald = self._order(paid_via_split_parent=True, payment_method="mollie")
        onbetaald = self._order(paid_via_split_parent=False, payment_method="not_paid")

        self.assertTrue(betaald.is_paid)
        self.assertFalse(onbetaald.is_paid)

    def test_packing_slip_text_betaald_via_samengestelde_bestelling(self) -> None:
        """Vlag=True -> pakbon/betaalkaart-tekst 'Betaald via samengestelde bestelling'."""
        order = self._order(paid_via_split_parent=True, payment_method="mollie")

        self.assertEqual(order.packing_slip_payment_text, "Betaald via samengestelde bestelling")

    def test_packing_slip_text_zonder_vlag_ongewijzigd(self) -> None:
        """Zonder vlag blijft de bestaande tekst staan (geen regressie)."""
        order = self._order(paid_via_split_parent=False, payment_method="not_paid")

        self.assertEqual(order.packing_slip_payment_text, "Nog niet betaald")
