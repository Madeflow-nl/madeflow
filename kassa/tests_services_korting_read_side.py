"""Read-side van de kassakorting: bon, orderlijst (Geschiedenis) en retour rekenen het gekorte bedrag."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import override_settings

from core.models.audit_log import AuditLog
from core.test_base import MadeFlowTestCase
from kassa.services.checkout import checkout_counter_sale
from kassa.services.kassa_korting import KassaKorting
from kassa.services.retour import process_retour
from kassa.tests_korting_verkooppaden import _code, _kassier
from orders.models import Order
from orders.services.korting_weergave import korting_op_order
from orders.services.receipt import build_receipt_context, render_receipt_html
from promotions.models import PromoCode


@override_settings(ALLOWED_HOSTS=["*"])
class KortingReadSideTests(MadeFlowTestCase):
    kassa_host: str
    product: Any
    cashier: User

    def setUp(self) -> None:
        super().setUp()
        self.kassa = _kassier(self, "kassaleeskant")  # product 5,00 incl.

    def _verkoop(self, korting: KassaKorting | None) -> Order:
        return checkout_counter_sale(
            tenant=self.tenant,
            lines=[{"product_id": self.product.pk, "quantity": 2}],
            method="contant",
            idempotency_key=uuid4(),
            actor=self.cashier,
            korting=korting,
        ).order

    def test_bon_toont_handmatige_korting(self) -> None:
        order = self._verkoop(KassaKorting("pct", Decimal("10")))
        context = build_receipt_context(order)
        self.assertEqual(
            (context["korting_label"], context["korting_bedrag"]), ("Korting 10%", "1,00")
        )
        self.assertEqual(context["total_incl"], "9,00")
        self.assertIn("Waarvan Korting 10%", render_receipt_html(order))

    def test_bon_toont_actiecode_en_euro_zonder_procent(self) -> None:
        _code(self, "KASSATEST", PromoCode.KIND_EUR, discount_amount=Decimal("2.50"))
        code = self._verkoop(KassaKorting("code", code="KASSATEST"))
        self.assertEqual(korting_op_order(code).label, "Actiekorting KASSATEST")  # type: ignore[union-attr]
        euro = self._verkoop(KassaKorting("eur", Decimal("1.5")))
        self.assertEqual(korting_op_order(euro).label, "Korting")  # type: ignore[union-attr]
        half = self._verkoop(KassaKorting("pct", Decimal("12.5")))
        self.assertEqual(korting_op_order(half).label, "Korting 12,5%")  # type: ignore[union-attr]

    def test_zonder_korting_geen_regel(self) -> None:
        order = self._verkoop(None)
        self.assertIsNone(korting_op_order(order))
        self.assertEqual(build_receipt_context(order)["korting_label"], "")
        self.assertNotIn("Waarvan", render_receipt_html(order))

    def test_geschiedenis_krijgt_korting_bedrag(self) -> None:
        order = self._verkoop(KassaKorting("eur", Decimal("2")))
        resp = self.kassa.get(
            "/orders/api/list/?filter=geschiedenis&period=all&show_all=true&limit=50",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        items = data.get("orders") or data.get("items") or data.get("results") or []
        item = next(i for i in items if i["id"] == order.pk)
        self.assertEqual((item["korting_bedrag"], item["total"]), ("2.00", "8.00"))

    def test_retour_geeft_het_gekorte_bedrag_terug(self) -> None:
        order = self._verkoop(KassaKorting("eur", Decimal("3")))
        process_retour(
            tenant=self.tenant,
            order_id=order.pk,
            reden="Verkeerd aangeslagen",
            refund_methode="contant",
            actor=self.cashier,
        )
        log = AuditLog.objects.get(action="kassa_retour", target_id=order.pk)
        self.assertIn("7.00", str(log.__dict__))
