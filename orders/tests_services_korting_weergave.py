"""korting_op_order: label en bedrag van de korting op een order (kassabon, PLAN_KASSA_ACTIECODES)."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from core.test_base import MadeFlowTestCase
from kassa.services.checkout import checkout_counter_sale
from kassa.services.kassa_korting import KassaKorting
from kassa.tests_korting_verkooppaden import _code, _kassier
from orders.models import Order
from orders.services.korting_weergave import korting_op_order
from promotions.models import PromoCode


class KortingOpOrderTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        _kassier(self, "kassaweergave")  # product 5,00 incl.

    def _verkoop(self, korting: KassaKorting | None) -> Order:
        return checkout_counter_sale(
            tenant=self.tenant,
            lines=[{"product_id": self.product.pk, "quantity": 2}],  # type: ignore[attr-defined]
            method="contant",
            idempotency_key=uuid4(),
            korting=korting,
        ).order

    def test_labels_en_bedrag(self) -> None:
        _code(self, "KASSATEST", PromoCode.KIND_EUR, discount_amount=Decimal("2.50"))
        for korting, label, bedrag in (
            (KassaKorting("pct", Decimal("10")), "Korting 10%", "1.00"),
            (KassaKorting("pct", Decimal("12.5")), "Korting 12,5%", "1.25"),
            (KassaKorting("eur", Decimal("2")), "Korting", "2.00"),
            (KassaKorting("code", code="KASSATEST"), "Actiekorting KASSATEST", "2.50"),
        ):
            with self.subTest(label=label):
                weergave = korting_op_order(self._verkoop(korting))
                assert weergave is not None
                self.assertEqual((weergave.label, weergave.bedrag_incl), (label, Decimal(bedrag)))

    def test_zonder_korting_none_en_geen_query_met_bedrag(self) -> None:
        order = self._verkoop(None)
        self.assertIsNone(korting_op_order(order))
        with self.assertNumQueries(0):
            self.assertIsNone(korting_op_order(order, Decimal("0")))
