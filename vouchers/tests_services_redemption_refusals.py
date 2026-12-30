"""Inwisselen weigert wat niet kan: de bon, het bedrag of de bestelling klopt niet."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.test_base import MadeFlowTestCase
from orders.models import Order
from payments.models import Payment
from vouchers.services import redemption as r
from vouchers.services.redemption import VoucherError, quote_voucher, redeem_voucher
from vouchers.tests_hulp import (
    maak_bon,
    maak_bonproduct,
    maak_product,
    open_rekening,
    zet_bonnen_aan,
)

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


class WeigerenTests(_Opzet):
    def test_onbekende_code(self) -> None:
        self.weigert(r.VOUCHER_UNKNOWN, code="R3WN-6GJC-8VYA")

    def test_lege_bon(self) -> None:
        self.bon.balance = D("0.00")
        self.bon.save(update_fields=["balance"])
        self.weigert(r.VOUCHER_EMPTY)

    def test_verlopen_bon_noemt_de_laatste_dag(self) -> None:
        self.bon.valid_until = date(2020, 12, 3)
        self.bon.save(update_fields=["valid_until"])
        with self.assertRaises(VoucherError) as ctx:
            quote_voucher(self.tenant, CODE)
        self.assertEqual(ctx.exception.source_message, r.VOUCHER_EXPIRED)
        self.assertIn("3 december 2020", str(ctx.exception))
        self.weigert(r.VOUCHER_EXPIRED)

    def test_geblokkeerde_bon(self) -> None:
        from django.utils import timezone

        self.bon.blocked_at = timezone.now()
        self.bon.save(update_fields=["blocked_at"])
        self.weigert(r.VOUCHER_BLOCKED)

    def test_meer_dan_het_saldo(self) -> None:
        self.bon.balance = D("10.00")
        self.bon.save(update_fields=["balance"])
        self.weigert(r.VOUCHER_OVER_BALANCE, amount=D("10.01"))

    def test_meer_dan_er_openstaat(self) -> None:
        self.weigert(r.VOUCHER_OVER_ORDER, amount=self.totaal + D("0.01"))

    def test_bedrag_nul_of_negatief(self) -> None:
        self.weigert(r.VOUCHER_AMOUNT, amount=D("0.00"))
        self.weigert(r.VOUCHER_AMOUNT, amount=D("-1.00"))

    def test_cadeaubonnen_uit(self) -> None:
        self.tenant.gift_vouchers_enabled = False
        self.tenant.save(update_fields=["gift_vouchers_enabled"])
        self.order = Order.objects.get(pk=self.order.pk)
        self.weigert(r.VOUCHER_DISABLED)

    def test_niets_meer_open(self) -> None:
        redeem_voucher(order=self.order, code=CODE)
        maak_bon(self.tenant, "R3WN-6GJC-8VYA", "10.00")
        with self.assertRaises(VoucherError) as ctx:
            redeem_voucher(order=self.order, code="R3WN-6GJC-8VYA")
        self.assertEqual(ctx.exception.source_message, r.VOUCHER_NOTHING_OPEN)

    def test_een_cadeaubon_koop_je_niet_met_een_cadeaubon(self) -> None:
        bonproduct = maak_bonproduct(self.tenant, self.price_category, "10.00")
        self.order = open_rekening(self.tenant, [{"product_id": bonproduct.pk, "quantity": 1}])
        self.weigert(r.VOUCHER_BUYS_VOUCHER)
