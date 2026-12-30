"""Uitgifte: een betaalde bonregel wordt een bon met saldo; wat niet kan, wordt geweigerd."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY
from core.models import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingConfig, FreeLinePreset, Order
from orders.services.order_status import OrderStatusService
from vouchers.models import GiftVoucher, GiftVoucherMutation
from vouchers.services.issuance import (
    has_voucher_line,
    is_voucher_line,
    issue_vouchers_for_order,
    package_books_vouchers,
    voucher_lines,
    vouchers_for_order,
)
from vouchers.tests_hulp import maak_bonproduct, maak_product, verkoop, zet_bonnen_aan


class _Opzet(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        self.bon = maak_bonproduct(self.tenant, self.price_category)
        self.coupe = maak_product(self.tenant, self.price_category, self.vat_laag)


class UitgifteTests(_Opzet):
    def test_twee_verkochte_bonnen_worden_twee_bonnen_van_de_stukprijs(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.bon.pk, "quantity": 2}]).order
        bonnen = vouchers_for_order(order)
        self.assertEqual([b.sequence for b in bonnen], [1, 2])
        for bon in bonnen:
            self.assertEqual(bon.initial_amount, Decimal("25.00"))
            self.assertEqual(bon.balance, Decimal("25.00"))
            self.assertEqual(bon.origin, GiftVoucher.Origin.SALE)
            self.assertIsNone(bon.valid_until)
        self.assertEqual(len({b.code_digest for b in bonnen}), 2)

    def test_elke_uitgegeven_bon_heeft_een_verkoopmutatie(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.bon.pk, "quantity": 1}]).order
        (mutatie,) = GiftVoucherMutation.objects.for_tenant(self.tenant)
        self.assertEqual(mutatie.kind, GiftVoucherMutation.Kind.SALE)
        self.assertEqual(mutatie.amount, Decimal("25.00"))
        self.assertEqual(mutatie.order, order)

    def test_opnieuw_uitgeven_maakt_geen_extra_bon(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.bon.pk, "quantity": 2}]).order
        self.assertEqual(issue_vouchers_for_order(order), [])
        self.assertEqual(GiftVoucher.objects.for_tenant(self.tenant).count(), 2)

    def test_gewone_regel_levert_geen_bon(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.coupe.pk, "quantity": 2}]).order
        self.assertFalse(has_voucher_line(order))
        self.assertEqual(vouchers_for_order(order), [])

    def test_alleen_de_regel_met_grootboekcode_tegoedbon_is_een_bonregel(self) -> None:
        order = verkoop(
            self.tenant,
            [
                {"product_id": self.bon.pk, "quantity": 1},
                {"product_id": self.coupe.pk, "quantity": 1},
            ],
        ).order
        bonregel, couperegel = order.lines.order_by("pk")
        self.assertTrue(is_voucher_line(bonregel))
        self.assertFalse(is_voucher_line(couperegel))

    def test_bon_en_gewoon_product_in_een_verkoop(self) -> None:
        order = verkoop(
            self.tenant,
            [
                {"product_id": self.bon.pk, "quantity": 1},
                {"product_id": self.coupe.pk, "quantity": 1},
            ],
        ).order
        self.assertEqual(len(voucher_lines(order)), 1)
        self.assertEqual(len(vouchers_for_order(order)), 1)

    def test_vrije_verkoopknop_met_tegoedbon_levert_een_bon_van_het_vrije_bedrag(self) -> None:
        nul = self.bon.vat_category
        assert nul is not None
        knop = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Cadeaubon",
            vat_category=nul,
            ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY,
        )
        order = verkoop(
            self.tenant,
            [{"free_amount": Decimal("40.00"), "preset_id": knop.pk, "quantity": 1}],
        ).order
        (bon,) = vouchers_for_order(order)
        self.assertEqual(bon.initial_amount, Decimal("40.00"))

    def test_geldigheid_van_de_bakkerij_bepaalt_de_laatste_dag(self) -> None:
        self.tenant.gift_voucher_valid_months = 24
        self.tenant.save(update_fields=["gift_voucher_valid_months"])
        with patch("vouchers.services.issuance.timezone.localdate", return_value=date(2026, 12, 5)):
            order = verkoop(self.tenant, [{"product_id": self.bon.pk, "quantity": 1}]).order
        self.assertEqual(vouchers_for_order(order)[0].valid_until, date(2028, 12, 5))

    def test_onbetaalde_bestelling_levert_nog_geen_bon(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.bon.pk, "quantity": 1}]).order
        order.payments.update(status="open")
        GiftVoucherMutation.objects.for_tenant(self.tenant).delete()
        GiftVoucher.objects.for_tenant(self.tenant).delete()
        order = Order.objects.get(pk=order.pk)
        self.assertEqual(issue_vouchers_for_order(order), [])

    def test_uitgifte_logt_de_bon_zonder_de_code(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.bon.pk, "quantity": 1}]).order
        (bon,) = vouchers_for_order(order)
        log = ActivityLog.objects.filter(tenant=self.tenant, action="gift_voucher_issued").get()
        self.assertNotIn(bon.code, str(log.changes) + log.target_label)
        self.assertIn(bon.code_tail, log.target_label)

    def test_statuswissel_naar_verwerkt_geeft_de_bon_ook_zonder_kassa(self) -> None:
        """Webshop: de betaalde bestelling gaat naar verwerkt en de bon ontstaat daar."""
        order = verkoop(self.tenant, [{"product_id": self.bon.pk, "quantity": 1}]).order
        GiftVoucherMutation.objects.for_tenant(self.tenant).delete()
        GiftVoucher.objects.for_tenant(self.tenant).delete()
        Order.objects.filter(pk=order.pk).update(status="pending")
        order = Order.objects.get(pk=order.pk)
        OrderStatusService().transition(order, "processing", via="system", skip_auto_invoice=True)
        self.assertEqual(len(vouchers_for_order(order)), 1)


class PakketTests(MadeFlowTestCase):
    def test_zonder_boekhoudpakket_kan_het_tegoed_geboekt_worden(self) -> None:
        self.assertTrue(package_books_vouchers(self.tenant))

    def test_exact_kan_het_tegoed_boeken_en_moneybird_niet(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True
        )
        self.assertTrue(package_books_vouchers(self.tenant))
        config.provider = "moneybird"
        config.save(update_fields=["provider"])
        self.tenant.refresh_from_db()
        self.assertFalse(package_books_vouchers(self.tenant))


class UitgifteIsolationTests(TwoTenantTestCase):
    def test_bon_van_de_ene_bakkerij_hoort_niet_bij_de_andere(self) -> None:
        zet_bonnen_aan(self.tenant)
        bon = maak_bonproduct(self.tenant, self.price_category)
        order = verkoop(self.tenant, [{"product_id": bon.pk, "quantity": 1}]).order
        self.assertEqual(len(vouchers_for_order(order)), 1)
        self.assertFalse(GiftVoucher.objects.for_tenant(self.other_tenant).exists())
