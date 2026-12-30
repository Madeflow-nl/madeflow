"""De bon noemt elke betaalwijze met haar bedrag als er in delen betaald is."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.receipt import build_receipt_context
from payments.models import Payment


class BonInDelenTests(MadeFlowTestCase):
    def _label(self, *betalingen: tuple[str, str]) -> str:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            payment_method=betalingen[-1][0],
            total=sum((Decimal(b) for _, b in betalingen), Decimal("0")),
        )
        for methode, bedrag in betalingen:
            Payment.objects.create(
                order=order, method=methode, amount=Decimal(bedrag), status="paid"
            )
        return str(build_receipt_context(order)["payment_label"])

    def test_in_delen_betaald(self) -> None:
        self.assertEqual(
            self._label(("contant", "5.00"), ("pin", "2.50")), "Pin 2,50, Contant 5,00"
        )

    def test_gewoon_of_twee_keer_dezelfde_betaalwijze(self) -> None:
        self.assertEqual(self._label(("pin", "3.00")), "Pin")
        self.assertEqual(self._label(("pin", "3.00"), ("pin", "1.00")), "Pin")
