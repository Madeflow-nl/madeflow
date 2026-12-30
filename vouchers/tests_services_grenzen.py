"""Grensgevallen uit de koude blik (5 dec 2026): waar een bon via een zijdeur fout kon gaan."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import AccountingConfig, Order, OrderCreatedVia, OrderLine
from orders.services.order_cancel import OrderCancelService
from orders.services.order_settlement import SettlementError, _settle_on_account
from orders.services.order_status import OrderStatusService
from payments.models import Payment
from vouchers.models import GiftVoucher
from vouchers.services.admin import save_voucher_settings
from vouchers.services.issuance import vouchers_for_order
from vouchers.services.redemption import (
    VOUCHER_NO_PACKAGE,
    VoucherError,
    quote_voucher,
    redeem_voucher,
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
        self.bonproduct = maak_bonproduct(self.tenant, self.price_category, "25.00")
        self.regels = [{"product_id": self.coupe.pk, "quantity": 2}]


class AnnulerenMetTerugbetalingTests(_Opzet):
    def test_gebruikte_verkochte_bon_weigert_voor_er_iets_wordt_teruggestort(self) -> None:
        verkocht = verkoop(self.tenant, [{"product_id": self.bonproduct.pk, "quantity": 1}]).order
        (bon,) = vouchers_for_order(verkocht)
        redeem_voucher(
            order=open_rekening(self.tenant, self.regels), code=bon.code, amount=D("5.00")
        )
        dienst = OrderCancelService()
        with (
            patch.object(dienst, "_has_refundable_payment", return_value=True),
            patch.object(dienst, "refund_only") as terugstorten,
            self.assertRaises(ValueError),
        ):
            dienst.cancel(verkocht, reason="Toch niet", refund=True)
        terugstorten.assert_not_called()
        self.assertEqual(Order.objects.get(pk=verkocht.pk).status, "completed")


class MisluktePinTests(_Opzet):
    def test_mislukte_betaling_op_een_open_rekening_zet_de_bon_niet_terug(self) -> None:
        """Het bondeel blijft betaald tellen, dus het saldo mag niet terug op de bon."""
        bon = maak_bon(self.tenant, CODE, "25.00")
        order = open_rekening(self.tenant, self.regels)
        redeem_voucher(order=order, code=CODE, amount=D("10.00"))
        Order.objects.filter(pk=order.pk).update(status="pending")
        order = Order.objects.get(pk=order.pk)
        OrderStatusService().transition(order, "failed", via="system")
        bon.refresh_from_db()
        self.assertEqual(bon.balance, D("15.00"))
        self.assertEqual(order.amount_paid, D("10.00"))


class OpRekeningTests(_Opzet):
    def _bestelling(self) -> Order:
        klant = Customer.objects.create(tenant=self.tenant, name="Bedrijf", email="b@example.com")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=klant,
            status="processing",
            fulfilment_type="pickup",
            payment_method="not_paid",
            created_via=OrderCreatedVia.WEBSHOP,
            order_date=timezone.now(),
            total=D("25.00"),
            total_tax=D("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.bonproduct,
            quantity=1,
            unit_price=D("25.00"),
            total_price=D("25.00"),
            total_tax=D("0.00"),
            tax_rate=D("0"),
        )
        return order

    def test_bestelling_met_een_bon_kan_niet_op_rekening_worden_afgerond(self) -> None:
        order = self._bestelling()
        with self.assertRaises(SettlementError):
            _settle_on_account(order)
        self.assertEqual(Order.objects.get(pk=order.pk).payment_method, "not_paid")

    def test_bestelling_zonder_bon_kan_gewoon_op_rekening(self) -> None:
        order = self._bestelling()
        order.lines.all().delete()
        _settle_on_account(order)
        self.assertEqual(Order.objects.get(pk=order.pk).payment_method, "on_account")


class UitgezetTests(_Opzet):
    def test_na_uitzetten_gaat_een_bondeel_bij_annuleren_nog_terug_op_de_bon(self) -> None:
        bon = maak_bon(self.tenant, CODE, "25.00")
        order = open_rekening(self.tenant, self.regels)
        redeem_voucher(order=order, code=CODE, amount=D("10.00"))
        save_voucher_settings(tenant=self.tenant, actor=self.user, enabled=False, valid_months=None)
        order = Order.objects.get(pk=order.pk)
        OrderStatusService().transition(order, "cancelled", via="system", notify_customer=False)
        bon.refresh_from_db()
        self.assertEqual(bon.balance, D("25.00"))

    def test_na_uitzetten_vervalt_een_verkochte_bon_nog_bij_retour(self) -> None:
        verkocht = verkoop(
            self.tenant, [{"product_id": self.bonproduct.pk, "quantity": 1}], method="contant"
        ).order
        (bon,) = vouchers_for_order(verkocht)
        save_voucher_settings(tenant=self.tenant, actor=self.user, enabled=False, valid_months=None)
        verkocht = Order.objects.get(pk=verkocht.pk)
        OrderStatusService().transition(verkocht, "refunded", via="system")
        bon.refresh_from_db()
        self.assertEqual(bon.balance, D("0.00"))
        self.assertIsNotNone(bon.blocked_at)

    def test_na_uitzetten_geeft_een_nieuwe_verkoop_geen_bon_meer(self) -> None:
        save_voucher_settings(tenant=self.tenant, actor=self.user, enabled=False, valid_months=None)
        self.tenant.refresh_from_db()
        verkoop(self.tenant, [{"product_id": self.bonproduct.pk, "quantity": 1}])
        self.assertFalse(GiftVoucher.objects.for_tenant(self.tenant).exists())

    def test_bakkerij_die_nooit_cadeaubonnen_had_staat_niet_op_in_gebruik(self) -> None:
        from core.models import Tenant

        nieuw = Tenant.objects.create(name="Nieuw", slug="nieuw", domain="nieuw.test")
        self.assertFalse(nieuw.gift_vouchers_in_use)
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.gift_vouchers_in_use)


class PakketLaterGekoppeldTests(_Opzet):
    def test_moneybird_gekoppeld_na_het_aanzetten_stopt_inwisselen_en_saldo_tonen(self) -> None:
        maak_bon(self.tenant, CODE, "25.00")
        order = open_rekening(self.tenant, self.regels)
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        order = Order.objects.get(pk=order.pk)
        for actie in (
            lambda: redeem_voucher(order=order, code=CODE),
            lambda: quote_voucher(order.tenant, CODE),
        ):
            with self.assertRaises(VoucherError) as ctx:
                actie()
            self.assertEqual(ctx.exception.source_message, VOUCHER_NO_PACKAGE)
        self.assertFalse(Payment.objects.filter(order=order).exists())
