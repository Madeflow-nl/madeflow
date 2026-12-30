"""Beheer van cadeaubonnen door de eigenaar: aanzetten, overzicht, blokkeren, overnemen."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig
from vouchers.models import GiftVoucher, GiftVoucherMutation
from vouchers.services.admin import (
    VoucherAdminError,
    block_voucher,
    import_voucher,
    save_voucher_settings,
    unblock_voucher,
    voucher_overview,
)
from vouchers.services.codes import find_voucher
from vouchers.services.redemption import redeem_voucher
from vouchers.tests_hulp import maak_bon, maak_bonproduct, maak_product, open_rekening, verkoop

D = Decimal


class InstellingenTests(TwoTenantTestCase):
    def test_aanzetten_met_geldigheid_wordt_bewaard_en_gelogd(self) -> None:
        save_voucher_settings(tenant=self.tenant, actor=self.user, enabled=True, valid_months=24)
        self.tenant.refresh_from_db()
        self.assertEqual(
            (self.tenant.gift_vouchers_enabled, self.tenant.gift_voucher_valid_months), (True, 24)
        )
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="gift_vouchers_settings").exists()
        )
        self.other_tenant.refresh_from_db()
        self.assertFalse(self.other_tenant.gift_vouchers_enabled)

    def test_aanzetten_kan_niet_bij_een_boekhoudpakket_dat_tegoed_niet_boekt(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        with self.assertRaises(VoucherAdminError):
            save_voucher_settings(
                tenant=self.tenant, actor=self.user, enabled=True, valid_months=None
            )
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.gift_vouchers_enabled)

    def test_uitzetten_mag_altijd(self) -> None:
        save_voucher_settings(tenant=self.tenant, actor=self.user, enabled=True, valid_months=None)
        save_voucher_settings(tenant=self.tenant, actor=self.user, enabled=False, valid_months=None)
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.gift_vouchers_enabled)

    def test_geldigheid_onder_twee_jaar_weigert_ook_zonder_formulier(self) -> None:
        with self.assertRaises(VoucherAdminError):
            save_voucher_settings(
                tenant=self.tenant, actor=self.user, enabled=True, valid_months=12
            )


class OverzichtTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        save_voucher_settings(tenant=self.tenant, actor=self.user, enabled=True, valid_months=None)
        self.tenant.refresh_from_db()

    def test_overzicht_toont_bonnen_met_saldo_herkomst_en_wat_in_omloop_is(self) -> None:
        product = maak_bonproduct(self.tenant, self.price_category, "25.00")
        order = verkoop(self.tenant, [{"product_id": product.pk, "quantity": 1}]).order
        leeg = maak_bon(self.tenant, "R3WN-6GJC-8VYA", "10.00", balance=D("0.00"))
        maak_bon(self.other_tenant, "7K2M-9XQP-4HTD", "99.00")
        overzicht = voucher_overview(self.tenant)
        self.assertEqual(overzicht.outstanding, D("25.00"))
        self.assertEqual((overzicht.usable, overzicht.usable_count), (D("25.00"), 1))
        self.assertEqual(overzicht.total_count, 2)
        per_tail = {rij.voucher.code_tail: rij for rij in overzicht.rows}
        self.assertEqual(per_tail[leeg.code_tail].status, "leeg")
        verkocht = next(r for r in overzicht.rows if r.voucher.pk != leeg.pk)
        self.assertEqual(verkocht.status, "actief")
        self.assertEqual(verkocht.order_number, order.order_number)
        self.assertEqual([m.kind for m in verkocht.mutations], ["sale"])

    def test_overzicht_kost_een_vast_aantal_querys(self) -> None:
        for i in range(5):
            maak_bon(self.tenant, f"7K2M-9XQP-4HT{'23456'[i]}", "10.00")
        with self.assertNumQueries(3):  # totalen, bonnen met orderregel, mutaties
            overzicht = voucher_overview(self.tenant)
            [m.kind for rij in overzicht.rows for m in rij.mutations]

    def test_verlopen_en_geblokkeerde_bon_blijven_tegoed_maar_zijn_niet_te_besteden(self) -> None:
        maak_bon(self.tenant, "7K2M-9XQP-4HT2", "10.00", valid_until=date(2020, 1, 1))
        geblokkeerd = maak_bon(self.tenant, "7K2M-9XQP-4HT3", "10.00")
        block_voucher(tenant=self.tenant, actor=self.user, voucher=geblokkeerd)
        overzicht = voucher_overview(self.tenant)
        self.assertEqual(sorted(r.status for r in overzicht.rows), ["geblokkeerd", "verlopen"])
        self.assertEqual(overzicht.outstanding, D("20.00"))
        self.assertEqual((overzicht.usable, overzicht.usable_count), (D("0.00"), 0))


class BlokkerenEnOvernemenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        save_voucher_settings(tenant=self.tenant, actor=self.user, enabled=True, valid_months=None)
        self.tenant.refresh_from_db()

    def test_geblokkeerde_bon_kan_niet_ingewisseld_worden_en_na_deblokkeren_weer_wel(self) -> None:
        bon = maak_bon(self.tenant, "7K2M-9XQP-4HTD", "25.00")
        coupe = maak_product(self.tenant, self.price_category, self.vat_laag)
        order = open_rekening(self.tenant, [{"product_id": coupe.pk, "quantity": 1}])
        block_voucher(tenant=self.tenant, actor=self.user, voucher=bon)
        with self.assertRaises(ValueError):
            redeem_voucher(order=order, code="7K2M-9XQP-4HTD")
        unblock_voucher(tenant=self.tenant, actor=self.user, voucher=bon)
        redeem_voucher(order=order, code="7K2M-9XQP-4HTD")
        acties = set(
            ActivityLog.objects.filter(tenant=self.tenant).values_list("action", flat=True)
        )
        self.assertLessEqual({"gift_voucher_blocked", "gift_voucher_unblocked"}, acties)

    def test_bon_van_een_andere_bakkerij_blokkeren_weigert(self) -> None:
        vreemd = maak_bon(self.other_tenant, "7K2M-9XQP-4HTD", "25.00")
        with self.assertRaises(VoucherAdminError):
            block_voucher(tenant=self.tenant, actor=self.user, voucher=vreemd)
        vreemd.refresh_from_db()
        self.assertIsNone(vreemd.blocked_at)

    def test_overnemen_maakt_een_bon_met_nieuwe_code_en_een_mutatie(self) -> None:
        bon, code = import_voucher(
            tenant=self.tenant, actor=self.user, amount=D("50.00"), valid_until=None
        )
        self.assertEqual(
            (bon.origin, bon.balance, bon.initial_amount), ("import", D("50.00"), D("50.00"))
        )
        self.assertEqual(find_voucher(self.tenant, code), bon)
        (mutatie,) = GiftVoucherMutation.objects.filter(voucher=bon)
        self.assertEqual(
            (mutatie.kind, mutatie.amount, mutatie.actor), ("import", D("50.00"), self.user)
        )
        log = ActivityLog.objects.filter(tenant=self.tenant, action="gift_voucher_imported").get()
        self.assertNotIn(code, log.target_label + str(log.changes))

    def test_overnemen_kan_alleen_als_cadeaubonnen_aan_staan_en_met_een_bedrag_boven_nul(
        self,
    ) -> None:
        with self.assertRaises(VoucherAdminError):
            import_voucher(tenant=self.tenant, actor=self.user, amount=D("0.00"), valid_until=None)
        with self.assertRaises(VoucherAdminError):
            import_voucher(
                tenant=self.other_tenant, actor=self.other_user, amount=D("10.00"), valid_until=None
            )
        self.assertFalse(GiftVoucher.objects.for_tenant(self.other_tenant).exists())
