"""Een teruggedraaide bonverkoop: de bon vervalt, tenzij er al iets van uitgegeven is."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from kassa.services.retour import process_retour
from orders.models import Order
from orders.services.order_status import InvalidTransitionError, OrderStatusService
from payments.models import Payment
from vouchers.models import GiftVoucher, GiftVoucherMutation
from vouchers.services.issuance import vouchers_for_order
from vouchers.services.redemption import redeem_voucher
from vouchers.services.restore import (
    sold_voucher_used,
    void_sold_vouchers,
)
from vouchers.tests_hulp import (
    maak_bon,
    maak_bonproduct,
    maak_product,
    open_rekening,
    verkoop,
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


class VerkochteBonRetourTests(_Opzet):
    def setUp(self) -> None:
        super().setUp()
        product = maak_bonproduct(self.tenant, self.price_category, "25.00")
        self.verkoop = verkoop(
            self.tenant, [{"product_id": product.pk, "quantity": 1}], method="contant"
        ).order
        (self.verkocht,) = vouchers_for_order(self.verkoop)

    def test_retour_van_een_ongebruikte_verkochte_bon_laat_de_bon_vervallen(self) -> None:
        self.assertFalse(sold_voucher_used(self.verkoop))
        process_retour(
            tenant=self.tenant,
            order_id=self.verkoop.pk,
            reden="Toch niet",
            refund_methode="contant",
            actor=self.user,
        )
        self.verkocht.refresh_from_db()
        self.assertEqual(self.verkocht.balance, D("0.00"))
        self.assertIsNotNone(self.verkocht.blocked_at)
        laatste = GiftVoucherMutation.objects.filter(voucher=self.verkocht).last()
        assert laatste is not None
        self.assertEqual((laatste.kind, laatste.amount), ("void", D("25.00")))

    def test_retour_van_een_gebruikte_verkochte_bon_wordt_geweigerd(self) -> None:
        order = open_rekening(self.tenant, self.regels)
        redeem_voucher(order=order, code=self.verkocht.code, amount=D("5.00"))
        self.assertTrue(sold_voucher_used(self.verkoop))
        with self.assertRaises(ValueError):
            process_retour(
                tenant=self.tenant,
                order_id=self.verkoop.pk,
                reden="Toch niet",
                refund_methode="contant",
                actor=self.user,
            )
        self.assertEqual(Order.objects.get(pk=self.verkoop.pk).status, "completed")
        self.verkocht.refresh_from_db()
        self.assertEqual(self.verkocht.balance, D("20.00"))

    def test_annuleren_buiten_de_kassa_om_weigert_ook_bij_een_gebruikte_bon(self) -> None:
        order = open_rekening(self.tenant, self.regels)
        redeem_voucher(order=order, code=self.verkocht.code, amount=D("5.00"))
        with self.assertRaises(InvalidTransitionError):
            OrderStatusService().transition(self.verkoop, "refunded", via="system")

    def test_vervallen_is_een_keer(self) -> None:
        self.assertEqual(void_sold_vouchers(self.verkoop), 1)
        self.assertEqual(void_sold_vouchers(self.verkoop), 0)
        self.assertFalse(Payment.objects.filter(order=self.verkoop, method="cadeaubon").exists())
