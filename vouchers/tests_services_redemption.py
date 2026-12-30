"""Inwisselen: een cadeaubon betaalt (een deel van) een bestelling, en nooit meer dan erop staat."""

from __future__ import annotations

from decimal import Decimal

from core.constants import GIFT_VOUCHER_METHOD
from core.models import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.services.daily_revenue import verdeling_gemengd
from payments.counter_payment_service import record_counter_split_payment
from payments.models import Payment
from vouchers.models import GiftVoucherMutation
from vouchers.services import redemption as r
from vouchers.services.redemption import VoucherError, quote_voucher, redeem_voucher
from vouchers.tests_hulp import maak_bon, maak_product, open_rekening, zet_bonnen_aan

CODE = "7K2M-9XQP-4HTD"
D = Decimal


class _Opzet(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        self.coupe = maak_product(self.tenant, self.price_category, self.vat_laag, "9.25")
        self.order = open_rekening(self.tenant, [{"product_id": self.coupe.pk, "quantity": 2}])
        self.bon = maak_bon(self.tenant, CODE, "25.00")
        self.totaal = self.order.total  # 2 coupes incl. 9% btw, minder dan de bon van 25

    def weigert(self, bericht: str, **kwargs: object) -> None:
        with self.assertRaises(VoucherError) as ctx:
            redeem_voucher(order=self.order, code=kwargs.pop("code", CODE), **kwargs)  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.source_message, bericht)
        self.assertFalse(Payment.objects.filter(order=self.order).exists())


class InwisselenTests(_Opzet):
    def test_bon_dekt_alles_en_de_rest_blijft_op_de_bon(self) -> None:
        uitkomst = redeem_voucher(order=self.order, code=CODE, actor=self.user)
        self.assertEqual(uitkomst.payment.amount, self.totaal)
        self.assertEqual(uitkomst.payment.method, GIFT_VOUCHER_METHOD)
        self.assertEqual(uitkomst.payment.status, "paid")
        self.assertEqual(uitkomst.balance, D("25.00") - self.totaal)
        self.assertTrue(uitkomst.settled)
        self.bon.refresh_from_db()
        self.assertEqual(self.bon.balance, D("25.00") - self.totaal)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_method, "cadeaubon")
        self.assertEqual(self.order.outstanding_balance, D("0"))

    def test_inwisselen_legt_een_mutatie_vast_met_bestelling_betaling_en_wie(self) -> None:
        uitkomst = redeem_voucher(order=self.order, code=CODE, actor=self.user)
        (mutatie,) = GiftVoucherMutation.objects.for_tenant(self.tenant)
        self.assertEqual(mutatie.kind, GiftVoucherMutation.Kind.REDEEM)
        self.assertEqual(mutatie.amount, self.totaal)
        self.assertEqual(
            (mutatie.order, mutatie.payment, mutatie.actor),
            (self.order, uitkomst.payment, self.user),
        )

    def test_bon_dekt_een_deel_en_gaat_leeg(self) -> None:
        self.bon.balance = D("10.00")
        self.bon.save(update_fields=["balance"])
        uitkomst = redeem_voucher(order=self.order, code=CODE)
        self.assertEqual(uitkomst.payment.amount, D("10.00"))
        self.assertEqual(uitkomst.balance, D("0.00"))
        self.assertFalse(uitkomst.settled)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_method, "not_paid")
        self.assertEqual(self.order.outstanding_balance, self.totaal - D("10.00"))

    def test_een_gekozen_deel_van_de_bon_inwisselen(self) -> None:
        uitkomst = redeem_voucher(order=self.order, code=CODE, amount=D("5.00"))
        self.assertEqual((uitkomst.payment.amount, uitkomst.balance), (D("5.00"), D("20.00")))

    def test_bon_en_pin_samen_staan_elk_op_hun_eigen_betaalwijze_in_de_omzet(self) -> None:
        redeem_voucher(order=self.order, code=CODE, amount=D("10.00"))
        record_counter_split_payment(
            order=self.order, method="pin", amount=self.totaal - D("10.00")
        )
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_method, "pin")
        self.assertEqual(
            verdeling_gemengd([self.order])[self.order.pk],
            {"cadeaubon": D("10.00"), "pin": self.totaal - D("10.00")},
        )

    def test_twee_bonnen_op_een_bestelling(self) -> None:
        maak_bon(self.tenant, "R3WN-6GJC-8VYA", "10.00")
        redeem_voucher(order=self.order, code="R3WN-6GJC-8VYA")
        uitkomst = redeem_voucher(order=self.order, code=CODE)
        self.assertEqual(uitkomst.payment.amount, self.totaal - D("10.00"))
        self.assertTrue(uitkomst.settled)

    def test_logregel_noemt_alleen_de_laatste_vier_tekens(self) -> None:
        redeem_voucher(order=self.order, code=CODE)
        log = ActivityLog.objects.filter(tenant=self.tenant, action="gift_voucher_redeemed").get()
        tekst = log.target_label + str(log.changes)
        self.assertIn("4HTD", tekst)
        self.assertNotIn("9XQP", tekst)

    def test_saldo_opvragen_geeft_saldo_en_laatste_vier(self) -> None:
        saldo = quote_voucher(self.tenant, "7k2m 9xqp 4htd")
        self.assertEqual((saldo.balance, saldo.tail, saldo.valid_until), (D("25.00"), "4HTD", None))


class InwisselenIsolationTests(TwoTenantTestCase):
    def test_bon_van_een_andere_bakkerij_is_onbekend(self) -> None:
        zet_bonnen_aan(self.tenant)
        zet_bonnen_aan(self.other_tenant)
        maak_bon(self.other_tenant, CODE, "25.00")
        coupe = maak_product(self.tenant, self.price_category, self.vat_laag)
        order = open_rekening(self.tenant, [{"product_id": coupe.pk, "quantity": 1}])
        with self.assertRaises(VoucherError) as ctx:
            redeem_voucher(order=order, code=CODE)
        self.assertEqual(ctx.exception.source_message, r.VOUCHER_UNKNOWN)
        with self.assertRaises(VoucherError):
            quote_voucher(self.tenant, CODE)
