"""Terugzetten: het bondeel gaat terug op de bon, nooit als contant geld de la uit."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from kassa.services.kastelling import systeem_kasgeld
from orders.services.order_status import OrderStatusService
from payments.models import Refund
from vouchers.models import GiftVoucher, GiftVoucherMutation
from vouchers.services.redemption import redeem_voucher
from vouchers.services.restore import (
    restore_vouchers_for_order,
)
from vouchers.tests_hulp import (
    maak_bon,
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
        self.coupe = maak_product(self.tenant, self.price_category, self.vat_laag)
        self.bon = maak_bon(self.tenant, CODE, "25.00")
        self.regels = [{"product_id": self.coupe.pk, "quantity": 2}]

    def saldo(self) -> Decimal:
        return GiftVoucher.objects.get(pk=self.bon.pk).balance


class TerugzettenTests(_Opzet):
    def test_annuleren_zet_het_ingewisselde_bedrag_terug_op_de_bon(self) -> None:
        order = open_rekening(self.tenant, self.regels)
        redeem_voucher(order=order, code=CODE, amount=D("10.00"))
        OrderStatusService().transition(order, "cancelled", via="system", notify_customer=False)
        self.assertEqual(self.saldo(), D("25.00"))
        soorten = [m.kind for m in GiftVoucherMutation.objects.for_tenant(self.tenant)]
        self.assertEqual(soorten, ["redeem", "restore"])

    def test_twee_keer_terugzetten_zet_een_keer_terug(self) -> None:
        order = open_rekening(self.tenant, self.regels)
        redeem_voucher(order=order, code=CODE, amount=D("10.00"))
        self.assertEqual(restore_vouchers_for_order(order), D("10.00"))
        self.assertEqual(restore_vouchers_for_order(order), D("0.00"))
        self.assertEqual(self.saldo(), D("25.00"))

    def test_terugzetten_legt_een_teruggave_vast_die_geen_kasgeld_is(self) -> None:
        order = open_rekening(self.tenant, self.regels)
        betaling = redeem_voucher(order=order, code=CODE, amount=D("10.00")).payment
        restore_vouchers_for_order(order, actor=self.user)
        teruggave = Refund.objects.get(payment=betaling)
        self.assertEqual((teruggave.amount, teruggave.status), (D("10.00"), "refunded"))
        self.assertEqual(teruggave.metadata["method"], "cadeaubon")
        self.assertEqual(systeem_kasgeld(self.tenant, None, timezone.now()), D("0.00"))

    def test_bestelling_zonder_bon_zet_niets_terug(self) -> None:
        order = open_rekening(self.tenant, self.regels)
        self.assertEqual(restore_vouchers_for_order(order), D("0.00"))
