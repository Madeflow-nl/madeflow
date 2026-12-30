"""Enkelvoudige cadeaubon: een ijsbon op 9% die alleen producten van 9% betaalt.

Zonder de boeking bij het inwisselen (``booking_ready``) weigeren verkoop en inwisselen hem;
met de boeking werkt hij, maar nooit voor meer dan er van zijn tarief openstaat.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY
from core.test_base import MadeFlowTestCase
from orders.models import DailyRevenue, Order
from orders.services.order_edit import OrderEditNotAllowed
from products.models import Product, ProductCategory, ProductPrice, VatCategory
from vouchers.models import GiftVoucher
from vouchers.services import admin as voucher_admin
from vouchers.services import redemption as r
from vouchers.services import sale_guard as g
from vouchers.services.redemption import VoucherError, quote_voucher, redeem_voucher
from vouchers.services.sale_guard import VoucherSaleError
from vouchers.services.single_purpose import (
    ensure_single_bon_kept,
    lowered_below_single_bon,
    rate_label,
    redeemed_at_rate,
    room_at_rate,
    single_purpose_rate,
)
from vouchers.tests_hulp import (
    maak_bon,
    maak_bonproduct,
    maak_product,
    open_rekening,
    verkoop,
    zet_bonnen_aan,
)

D = Decimal
CODE = "7K2M-9XQP-4HTD"
KLAAR = "vouchers.services.single_purpose.BOOKING_READY"
NEGEN = D("0.0900")


class _Opzet(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        self.ijsbonnen = ProductCategory.objects.create(
            tenant=self.tenant, name="IJsbonnen", single_purpose_voucher=True
        )
        self.ijsbon = Product.objects.create(
            tenant=self.tenant, name="IJsbon", is_active=True, vat_category=self.vat_laag
        )
        self.ijsbon.categories.add(self.ijsbonnen)
        ProductPrice.objects.create(
            product=self.ijsbon, category=self.price_category, price=D("10.00")
        )
        self.coupe = maak_product(self.tenant, self.price_category, self.vat_laag, "6.00")
        self.hoog = VatCategory.objects.create(
            tenant=self.tenant, slug="hoog-test", name="Hoog", rate=D("0.2100")
        )
        self.koffie = maak_product(self.tenant, self.price_category, self.hoog, "3.00")


class VerkoopTests(_Opzet):
    @patch(KLAAR, False)
    def test_zonder_boeking_weigert_de_kassa_een_ijsbon(self) -> None:
        with self.assertRaises(VoucherSaleError) as ctx:
            verkoop(self.tenant, [{"product_id": self.ijsbon.pk, "quantity": 1}])
        self.assertEqual(ctx.exception.source_message, g.SALE_SINGLE_NOT_YET)
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())

    @patch(KLAAR, True)
    def test_met_boeking_wordt_de_ijsbon_een_bon_van_9_procent_ter_waarde_van_de_prijs(
        self,
    ) -> None:
        verkoop(self.tenant, [{"product_id": self.ijsbon.pk, "quantity": 2}])
        bonnen = list(GiftVoucher.objects.for_tenant(self.tenant))
        self.assertEqual(len(bonnen), 2)
        for bon in bonnen:
            self.assertEqual(bon.vat_rate, NEGEN)
            self.assertEqual(
                bon.initial_amount, D("10.90")
            )  # € 10 excl., incl. 9%: wat de klant betaalde

    @patch(KLAAR, True)
    def test_ijsbon_op_nul_procent_wordt_geweigerd(self) -> None:
        nul = VatCategory.objects.create(
            tenant=self.tenant, slug="nul-test", name="Nul", rate=D("0")
        )
        self.ijsbon.vat_category = nul
        self.ijsbon.save(update_fields=["vat_category"])
        with self.assertRaises(VoucherSaleError) as ctx:
            verkoop(self.tenant, [{"product_id": self.ijsbon.pk, "quantity": 1}])
        self.assertEqual(ctx.exception.source_message, g.SALE_SINGLE_NEEDS_VAT)

    def test_variant_van_een_ijsbon_is_ook_enkelvoudig(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant,
            name="IJsbon",
            variant_name="€ 20",
            parent=self.ijsbon,
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(product=variant, category=self.price_category, price=D("20"))
        order = open_rekening(self.tenant, [{"product_id": self.coupe.pk, "quantity": 1}])
        regel = order.lines.first()
        assert regel is not None
        self.assertIsNone(single_purpose_rate(regel))
        regel.product = variant
        self.assertEqual(single_purpose_rate(regel), NEGEN)


class InwisselenTests(_Opzet):
    def setUp(self) -> None:
        super().setUp()
        # Twee coupes (9%, € 13,08 incl.) en een koffie (21%, € 3,63): de bon betaalt alleen coupes.
        self.order = open_rekening(
            self.tenant,
            [
                {"product_id": self.coupe.pk, "quantity": 2},
                {"product_id": self.koffie.pk, "quantity": 1},
            ],
        )
        self.bon = maak_bon(self.tenant, CODE, "20.00", vat_rate=NEGEN)

    def weigert(self, bericht: str, **kwargs: object) -> None:
        with self.assertRaises(VoucherError) as ctx:
            redeem_voucher(order=self.order, code=CODE, **kwargs)  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.source_message, bericht)

    @patch(KLAAR, False)
    def test_zonder_boeking_wordt_de_ijsbon_geweigerd(self) -> None:
        self.weigert(r.VOUCHER_SINGLE_NOT_YET)
        with self.assertRaises(VoucherError):
            quote_voucher(self.tenant, CODE)

    @patch(KLAAR, True)
    def test_ijsbon_betaalt_alleen_de_regels_van_9_procent(self) -> None:
        uitkomst = redeem_voucher(order=self.order, code=CODE)
        self.assertEqual(uitkomst.payment.amount, D("13.08"))
        self.assertEqual(uitkomst.balance, D("6.92"))
        self.assertFalse(uitkomst.settled)
        self.order.refresh_from_db()
        self.assertEqual(self.order.outstanding_balance, D("3.63"))

    @patch(KLAAR, True)
    def test_meer_dan_de_regels_van_9_procent_wordt_geweigerd(self) -> None:
        self.weigert(r.VOUCHER_SINGLE_OVER, amount=D("13.09"))

    @patch(KLAAR, True)
    def test_tweede_keer_telt_wat_er_al_met_een_ijsbon_betaald_is(self) -> None:
        redeem_voucher(order=self.order, code=CODE, amount=D("10.00"))
        self.assertEqual(redeemed_at_rate(self.order, NEGEN), D("10.00"))
        self.assertEqual(room_at_rate(self.order, NEGEN), D("3.08"))
        self.weigert(r.VOUCHER_SINGLE_OVER, amount=D("3.09"))

    @patch(KLAAR, True)
    def test_verlagen_onder_het_ingewisselde_bondeel_wordt_gemeld(self) -> None:
        self.assertIsNone(lowered_below_single_bon(self.order))
        redeem_voucher(order=self.order, code=CODE, amount=D("10.00"))
        self.assertIsNone(lowered_below_single_bon(self.order))
        coupes = self.order.lines.get(product=self.coupe)
        coupes.total_price, coupes.total_tax = D("7.34"), D("0.66")  # € 8,00 incl.
        coupes.save(update_fields=["total_price", "total_tax"])
        reden = lowered_below_single_bon(self.order)
        self.assertIsNotNone(reden)
        self.assertIn("minstens € 10,00", str(reden))
        with self.assertRaises(OrderEditNotAllowed):
            ensure_single_bon_kept(self.order)

    @patch(KLAAR, True)
    def test_niets_van_9_procent_open_wordt_geweigerd(self) -> None:
        self.order = open_rekening(self.tenant, [{"product_id": self.koffie.pk, "quantity": 1}])
        self.weigert(r.VOUCHER_SINGLE_NOTHING)

    @patch(KLAAR, True)
    def test_bestelling_met_factuur_wordt_geweigerd(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(wants_invoice=True)
        self.order.refresh_from_db()
        self.weigert(r.VOUCHER_SINGLE_INVOICE)

    @patch(KLAAR, True)
    def test_bestelling_die_al_in_de_dagomzet_staat_wordt_geweigerd(self) -> None:
        dagomzet = DailyRevenue.objects.create(tenant=self.tenant, date=date(2026, 3, 15))
        Order.objects.filter(pk=self.order.pk).update(daily_revenue=dagomzet)
        self.weigert(r.VOUCHER_SINGLE_BOOKED)

    @patch(KLAAR, True)
    def test_saldo_met_bestelling_geeft_het_maximum_en_het_tarief(self) -> None:
        quote = quote_voucher(self.tenant, CODE, self.order)
        self.assertEqual((quote.vat_rate, quote.max_amount), (NEGEN, D("13.08")))
        self.assertEqual(rate_label(NEGEN), "9%")
        self.assertEqual(rate_label(D("0.0550")), "5,5%")

    def test_gewone_bon_merkt_niets_van_het_tarief(self) -> None:
        maak_bon(self.tenant, "AAAA-BBBB-CCCC", "50.00")
        uitkomst = redeem_voucher(order=self.order, code="AAAA-BBBB-CCCC")
        self.assertEqual(uitkomst.payment.amount, D("16.71"))


class InstellingenTests(_Opzet):
    @patch(KLAAR, True)  # aanvinken bewaart alleen met de boeking erbij
    def test_categorieen_aanvinken_maar_nooit_die_van_de_gewone_bon(self) -> None:
        maak_bonproduct(self.tenant, self.price_category)
        tegoed = ProductCategory.objects.get(
            tenant=self.tenant, ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY
        )
        voucher_admin.save_voucher_settings(
            tenant=self.tenant,
            actor=self.user,
            enabled=True,
            valid_months=None,
            single_purpose_ids=[tegoed.pk],
        )
        self.ijsbonnen.refresh_from_db()
        tegoed.refresh_from_db()
        self.assertFalse(self.ijsbonnen.single_purpose_voucher)
        self.assertFalse(tegoed.single_purpose_voucher)

    def test_tegoed_in_omloop_telt_alleen_gewone_bonnen(self) -> None:
        maak_bon(self.tenant, CODE, "20.00", vat_rate=NEGEN)
        maak_bon(self.tenant, "AAAA-BBBB-CCCC", "5.00")
        overzicht = voucher_admin.voucher_overview(self.tenant)
        self.assertEqual(overzicht.outstanding, D("5.00"))
        self.assertEqual({row.tarief for row in overzicht.rows}, {"9%", ""})


class KolomstandaardTests(MadeFlowTestCase):
    """Oude code zonder het veld maakt nog een categorie aan (koude blik trein, punt 7)."""

    def test_vinkje_heeft_een_standaard_in_de_database(self) -> None:
        veld = ProductCategory._meta.get_field("single_purpose_voucher")
        self.assertIs(veld.db_default, False)
