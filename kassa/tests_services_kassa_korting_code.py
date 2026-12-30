"""Actiecodes aan de kassa via kassa_korting: alle vier de soorten, zelfde regels als de webshop."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.db import transaction

from kassa.services.kassa_korting import (
    KORTING_CODE_LEEG,
    KORTING_CODE_OFFLINE,
    KassaKorting,
    KortingError,
    KortingVoorOrder,
    apply_kassa_korting,
    prepare_kassa_korting,
)
from kassa.tests_services_kassa_korting import KassaKortingOpzet
from orders.models import ManualDiscount, Order
from orders.services.order_create import OrderLineInput, create_order
from promotions.models import PromoCode, PromoRedemption
from promotions.services.quote import PROMO_MAX_REACHED, PROMO_UNKNOWN, PROMO_USED

RATE = "promotions.services.redemption_discount.eur_rate"


class KassaCodeTests(KassaKortingOpzet):
    def _verkoop(self, voorbereid: KortingVoorOrder, method: str = "cash") -> Order:
        brood = self._artikel("Desem", "20.00")
        with transaction.atomic():
            order, _token = create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=brood.pk, quantity=1)],
                fulfilment_type="counter",
                payment_method=method,
                tenant=self.tenant,
                promo=voorbereid.promo,
            )
            apply_kassa_korting(order, voorbereid, user=self.user)
        order.refresh_from_db()
        return order

    def _code(self, kind: str, code: str = "KASSATEST", **fields: object) -> PromoCode:
        return super()._code(kind, code, **fields)

    def _prepare(  # type: ignore[override]
        self, code: str = "KASSATEST", method: str = "cash", email: str = "", offline: bool = False
    ) -> KortingVoorOrder:
        return prepare_kassa_korting(
            self.tenant,
            KassaKorting("code", code=code, email=email),
            payment_method=method,
            offline=offline,
        )

    def test_euro_and_percentage_codes_without_email(self) -> None:
        self._code(PromoCode.KIND_EUR, "TESTBON1", discount_amount=Decimal("12.50"), max_uses=1)
        self._code(PromoCode.KIND_PCT, "PROCENT10", discount_percentage=Decimal("10"))
        self.assertEqual(self._verkoop(self._prepare("TESTBON1")).total, Decimal("7.50"))
        self.assertEqual(self._verkoop(self._prepare(" procent10 ")).total, Decimal("18.00"))
        self.assertEqual(PromoRedemption.objects.filter(email="").count(), 2)
        self.assertFalse(ManualDiscount.objects.exists())

    def test_voucher_is_used_up_after_the_counter(self) -> None:
        self._code(PromoCode.KIND_EUR, "TESTBON1", discount_amount=Decimal("12.50"), max_uses=1)
        self._verkoop(self._prepare("TESTBON1"))
        with self.assertRaisesMessage(KortingError, PROMO_MAX_REACHED):
            self._prepare("TESTBON1")

    def test_gift_code_adds_a_free_line(self) -> None:
        cadeau = self._artikel("Tarwebloem", "13.25")
        self._code(PromoCode.KIND_PRODUCT, "CADEAU", reward_product=cadeau)
        order = self._verkoop(self._prepare("CADEAU"))
        self.assertEqual(order.total, Decimal("20.00"))
        gratis = order.lines.get(product=cadeau)
        self.assertEqual(gratis.total_price + (gratis.total_tax or 0), Decimal("0.00"))

    @patch(RATE, return_value=Decimal("89123.45"))
    def test_sats_only_with_bitcoin(self, _rate: MagicMock) -> None:
        self._code(PromoCode.KIND_SATS, "SATS", discount_sats=2100)
        contant = self._prepare("SATS", method="cash")
        self.assertIsNone(contant.promo)
        self.assertEqual(self._verkoop(contant).total, Decimal("20.00"))
        bitcoin = self._prepare("SATS", method="bitcoin")
        self.assertIsNotNone(bitcoin.promo)
        self.assertEqual(self._verkoop(bitcoin, method="bitcoin").total, Decimal("18.13"))

    def test_refusals_keep_the_webshop_texts(self) -> None:
        self._code(PromoCode.KIND_EUR, "KASSATEST", discount_amount=Decimal("1.00"))
        with self.assertRaisesMessage(KortingError, PROMO_UNKNOWN):
            self._prepare("BESTAATNIET")
        self._verkoop(self._prepare(email="anne@example.com"))
        with self.assertRaisesMessage(KortingError, PROMO_USED):
            self._prepare(email="Anne@example.com")
        with self.assertRaisesMessage(KortingError, KORTING_CODE_LEEG):
            self._prepare("  ")

    def test_inactive_or_expired_code_is_unknown(self) -> None:
        self._code(PromoCode.KIND_EUR, "UIT", discount_amount=Decimal("1.00"), is_active=False)
        with self.assertRaisesMessage(KortingError, PROMO_UNKNOWN):
            self._prepare("UIT")

    def test_code_is_refused_offline_manual_is_not(self) -> None:
        self._code(PromoCode.KIND_EUR, "KASSATEST", discount_amount=Decimal("1.00"))
        with self.assertRaisesMessage(KortingError, KORTING_CODE_OFFLINE):
            self._prepare(offline=True)
        handmatig = prepare_kassa_korting(
            self.tenant, KassaKorting("eur", Decimal("2")), payment_method="cash", offline=True
        )
        self.assertEqual(self._verkoop(handmatig).total, Decimal("18.00"))

    def test_no_discount_is_a_no_op(self) -> None:
        leeg = prepare_kassa_korting(self.tenant, None, payment_method="cash")
        self.assertEqual(self._verkoop(leeg).total, Decimal("20.00"))
        with self.assertRaises(ValueError):
            prepare_kassa_korting(self.tenant, KassaKorting("gratis"), payment_method="cash")
