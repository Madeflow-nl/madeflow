"""Vangnet bij de bonverkoop: wat niet verkocht mag worden, wordt geweigerd vóór het afrekenen."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from kassa.services.kassa_korting import KassaKorting
from orders.models import AccountingConfig, Order, OrderLine
from vouchers.models import GiftVoucher
from vouchers.services.redemption import redeem_voucher
from vouchers.services.restore import has_open_voucher_payment, restore_vouchers_for_order
from vouchers.services.sale_guard import (
    SALE_NOT_FOR_LATER,
    SALE_OFFLINE,
    SALE_PAID_WITH_VOUCHER,
    VoucherSaleError,
    check_new_line,
    check_voucher_line,
    refuse_discount_on_voucher_order,
    refuse_offline_voucher_sale,
    refuse_voucher_for_later,
)
from vouchers.tests_hulp import (
    maak_bon,
    maak_bonproduct,
    maak_product,
    open_rekening,
    verkoop,
    zet_bonnen_aan,
)


class _Opzet(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        self.bon = maak_bonproduct(self.tenant, self.price_category)
        self.coupe = maak_product(self.tenant, self.price_category, self.vat_laag)


class VangnetTests(_Opzet):
    def test_bonregel_met_btw_wordt_geweigerd_voor_het_afrekenen(self) -> None:
        met_btw = maak_bonproduct(self.tenant, self.price_category, vat=self.vat_laag)
        with self.assertRaises(VoucherSaleError):
            verkoop(self.tenant, [{"product_id": met_btw.pk, "quantity": 1}])
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())
        self.assertFalse(GiftVoucher.objects.for_tenant(self.tenant).exists())

    def test_moneybird_bakkerij_kan_geen_bon_verkopen(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        with self.assertRaises(VoucherSaleError):
            verkoop(self.tenant, [{"product_id": self.bon.pk, "quantity": 1}])
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())

    def test_korting_op_een_bestelling_met_een_bon_wordt_geweigerd(self) -> None:
        with self.assertRaises(VoucherSaleError):
            verkoop(
                self.tenant,
                [
                    {"product_id": self.bon.pk, "quantity": 1},
                    {"product_id": self.coupe.pk, "quantity": 1},
                ],
                korting=KassaKorting(soort="pct", waarde=Decimal("10")),
            )
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())

    def test_korting_zonder_bon_blijft_gewoon_werken(self) -> None:
        order = verkoop(
            self.tenant,
            [{"product_id": self.coupe.pk, "quantity": 2}],
            korting=KassaKorting(soort="pct", waarde=Decimal("10")),
        ).order
        refuse_discount_on_voucher_order(order)
        self.assertLess(order.total, Decimal("18.50"))

    def test_bakkerij_zonder_cadeaubonnen_verkoopt_het_product_zoals_voorheen(self) -> None:
        self.tenant.gift_vouchers_enabled = False
        self.tenant.save(update_fields=["gift_vouchers_enabled"])
        order = verkoop(self.tenant, [{"product_id": self.bon.pk, "quantity": 1}]).order
        self.assertEqual(order.status, "completed")
        self.assertFalse(GiftVoucher.objects.for_tenant(self.tenant).exists())
        check_voucher_line(order.lines.get())

    def test_regel_via_bewerken_met_btw_wordt_ook_geweigerd(self) -> None:
        met_btw = maak_bonproduct(self.tenant, self.price_category, vat=self.vat_laag)
        order = verkoop(self.tenant, [{"product_id": self.coupe.pk, "quantity": 1}]).order
        regel = OrderLine.objects.create(
            order=order,
            product=met_btw,
            quantity=1,
            unit_price=Decimal("25.00"),
            total_price=Decimal("25.00"),
            total_tax=Decimal("2.25"),
            tax_rate=Decimal("0.09"),
        )
        with self.assertRaises(VoucherSaleError):
            check_new_line(regel)
        check_new_line(order.lines.exclude(pk=regel.pk).get())


class BonBijbestellenNaBonbetalingTests(_Opzet):
    """Koude blik ronde 2, punt 6: eerst met bon A betalen, dan een bon bijbestellen."""

    def _bonregel_erbij(self, order: Order) -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=self.bon,
            quantity=1,
            unit_price=Decimal("25.00"),
            total_price=Decimal("25.00"),
            total_tax=Decimal("0"),
            tax_rate=Decimal("0"),
        )

    def test_bon_bijbestellen_na_een_bonbetaling_wordt_geweigerd(self) -> None:
        order = open_rekening(self.tenant, [{"product_id": self.coupe.pk, "quantity": 2}])
        redeem_voucher(order=order, code=maak_bon(self.tenant).code, amount=Decimal("5.00"))
        with self.assertRaises(VoucherSaleError) as ctx:
            check_new_line(self._bonregel_erbij(order))
        self.assertEqual(ctx.exception.source_message, SALE_PAID_WITH_VOUCHER)

    def test_na_terugzetten_mag_de_bon_er_weer_bij(self) -> None:
        order = open_rekening(self.tenant, [{"product_id": self.coupe.pk, "quantity": 2}])
        redeem_voucher(order=order, code=maak_bon(self.tenant).code, amount=Decimal("5.00"))
        restore_vouchers_for_order(order)
        check_new_line(self._bonregel_erbij(order))


class OfflineBonverkoopTests(_Opzet):
    """Koude blik ronde 2, punt 7: het vangnet zat alleen in het scherm."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.offline_kassa_enabled = True
        self.tenant.save(update_fields=["offline_kassa_enabled"])

    def test_server_weigert_een_offline_bonverkoop(self) -> None:
        with self.assertRaises(VoucherSaleError) as ctx:
            verkoop(
                self.tenant,
                [{"product_id": self.bon.pk, "quantity": 1}],
                offline_afgerekend_op=timezone.now() - timedelta(minutes=5),
            )
        self.assertEqual(ctx.exception.source_message, SALE_OFFLINE)
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())
        self.assertFalse(GiftVoucher.objects.for_tenant(self.tenant).exists())

    def test_offline_verkoop_zonder_bon_gaat_gewoon(self) -> None:
        order = verkoop(
            self.tenant,
            [{"product_id": self.coupe.pk, "quantity": 1}],
            offline_afgerekend_op=timezone.now() - timedelta(minutes=5),
        ).order
        self.assertEqual(order.status, "completed")

    def test_refuse_offline_voucher_sale_laat_een_bestelling_zonder_bon_door(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.coupe.pk, "quantity": 1}]).order
        refuse_offline_voucher_sale(order)


class BestellingVoorLaterTests(_Opzet):
    def test_refuse_voucher_for_later_weigert_alleen_een_bon(self) -> None:
        order = open_rekening(self.tenant, [{"product_id": self.coupe.pk, "quantity": 1}])
        refuse_voucher_for_later(order)
        OrderLine.objects.create(
            order=order,
            product=self.bon,
            quantity=1,
            unit_price=Decimal("25.00"),
            total_price=Decimal("25.00"),
            total_tax=Decimal("0"),
            tax_rate=Decimal("0"),
        )
        with self.assertRaises(VoucherSaleError) as ctx:
            refuse_voucher_for_later(order)
        self.assertEqual(ctx.exception.source_message, SALE_NOT_FOR_LATER)


class OpenBondeelTests(_Opzet):
    def test_has_open_voucher_payment_tot_het_bondeel_terug_is(self) -> None:
        order = open_rekening(self.tenant, [{"product_id": self.coupe.pk, "quantity": 2}])
        self.assertFalse(has_open_voucher_payment(order))
        redeem_voucher(order=order, code=maak_bon(self.tenant).code, amount=Decimal("5.00"))
        self.assertTrue(has_open_voucher_payment(order))
        restore_vouchers_for_order(order)
        self.assertFalse(has_open_voucher_payment(order))
