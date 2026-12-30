"""Weglopen en retour aan de kassa: het bondeel terug op de bon, alleen de rest uit de la."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from kassa.models import Table
from kassa.services.balierekening import geef_terug, open_balierekening
from kassa.services.kastelling import systeem_kasgeld
from kassa.services.retour import process_retour
from kassa.services.tafelplan import split_pay_table
from orders.models import Order
from orders.services.order_status import OrderStatusService
from payments.models import Refund
from vouchers.models import GiftVoucher
from vouchers.services.redemption import redeem_voucher
from vouchers.tests_hulp import (
    maak_bon,
    maak_product,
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


class WeglopenTests(_Opzet):
    def _rekening(self) -> Table:
        return open_balierekening(
            tenant=self.tenant, actor=self.user, lines=self.regels, idempotency_key=uuid4()
        )

    def test_klant_loopt_weg_na_bon_en_contant_alleen_het_contante_gaat_de_la_uit(self) -> None:
        tafel = self._rekening()
        order = Order.objects.get(pk=tafel.current_order_id or 0)
        redeem_voucher(order=order, code=CODE, amount=D("10.00"))
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=tafel.pk,
            method="contant",
            amount=D("5.00"),
        )
        contant = geef_terug(
            tenant=self.tenant, actor=self.user, table_id=tafel.pk, bedrag=D("15.00")
        )
        self.assertEqual(contant, D("5.00"))
        self.assertEqual(self.saldo(), D("25.00"))
        self.assertEqual(Order.objects.get(pk=order.pk).status, "cancelled")
        self.assertEqual(systeem_kasgeld(self.tenant, None, timezone.now()), D("0.00"))
        methodes = sorted(r.metadata["method"] for r in Refund.objects.filter(payment__order=order))
        self.assertEqual(methodes, ["cadeaubon", "contant"])

    def test_klant_loopt_weg_na_alleen_een_bon_er_gaat_geen_geld_terug(self) -> None:
        tafel = self._rekening()
        order = Order.objects.get(pk=tafel.current_order_id or 0)
        redeem_voucher(order=order, code=CODE, amount=D("10.00"))
        contant = geef_terug(
            tenant=self.tenant, actor=self.user, table_id=tafel.pk, bedrag=D("10.00")
        )
        self.assertEqual(contant, D("0.00"))
        self.assertEqual(self.saldo(), D("25.00"))

    def test_klant_loopt_weg_na_een_mislukte_pin_de_bon_komt_terug(self) -> None:
        # Koude blik ronde 2, punt 9: bij "eerst betalen" staat de rekening na een geweigerde
        # pin op mislukt; mislukt mag niet rechtstreeks naar geannuleerd.
        self.tenant.require_payment_before_processing = True
        self.tenant.save(update_fields=["require_payment_before_processing"])
        tafel = self._rekening()
        order = Order.objects.get(pk=tafel.current_order_id or 0)
        redeem_voucher(order=order, code=CODE, amount=D("10.00"))
        OrderStatusService().transition(order, "failed", via="system", notify_customer=False)
        contant = geef_terug(
            tenant=self.tenant, actor=self.user, table_id=tafel.pk, bedrag=D("10.00")
        )
        self.assertEqual(contant, D("0.00"))
        self.assertEqual(self.saldo(), D("25.00"))
        self.assertEqual(Order.objects.get(pk=order.pk).status, "cancelled")
        self.assertFalse(Table.objects.filter(pk=tafel.pk).exists())


class RetourTests(_Opzet):
    def _afgerond(self, bondeel: Decimal | None) -> Order:
        tafel = open_balierekening(
            tenant=self.tenant, actor=self.user, lines=self.regels, idempotency_key=uuid4()
        )
        order = Order.objects.get(pk=tafel.current_order_id or 0)
        redeem_voucher(order=order, code=CODE, amount=bondeel)
        order.refresh_from_db()
        if order.outstanding_balance > 0:
            split_pay_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=tafel.pk,
                method="contant",
                amount=order.outstanding_balance,
            )
        else:
            from kassa.services.tafelplan import _naar_afgerond

            _naar_afgerond(order)
        return Order.objects.get(pk=order.pk)

    def test_retour_van_bon_plus_contant_zet_de_bon_terug_en_haalt_de_rest_uit_de_la(self) -> None:
        order = self._afgerond(D("10.00"))
        self.assertEqual(order.status, "completed")
        nu = timezone.now()
        in_la = systeem_kasgeld(self.tenant, None, nu)
        self.assertEqual(in_la, order.total - D("10.00"))
        process_retour(
            tenant=self.tenant,
            order_id=order.pk,
            reden="Verkeerd",
            refund_methode="contant",
            actor=self.user,
        )
        self.assertEqual(self.saldo(), D("25.00"))
        self.assertEqual(Order.objects.get(pk=order.pk).status, "refunded")
        self.assertEqual(systeem_kasgeld(self.tenant, None, timezone.now()), D("0.00"))

    def test_retour_van_helemaal_met_bon_betaald_haalt_niets_uit_de_la(self) -> None:
        order = self._afgerond(None)
        process_retour(
            tenant=self.tenant,
            order_id=order.pk,
            reden="Verkeerd",
            refund_methode="contant",
            actor=self.user,
        )
        self.assertEqual(self.saldo(), D("25.00"))
        self.assertEqual(systeem_kasgeld(self.tenant, None, timezone.now()), D("0.00"))
