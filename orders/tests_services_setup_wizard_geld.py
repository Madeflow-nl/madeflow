"""Bitcoin en fooi aanzetten in de geldstap (PLAN_BOEKHOUDWIZARD, W8, besluiten 7 en 8)."""

from __future__ import annotations

from decimal import Decimal

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from orders.models import FreeLinePreset
from orders.services.accounting_setup_facts import setup_facts
from orders.services.setup_wizard import geld
from products.models import ProductCategory


class GeldBase(TwoTenantTestCase):
    def _kassa(self) -> None:
        KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="a" * 64, label="Toonbank"
        )


class TipTests(GeldBase):
    def test_ja_fooi_maakt_de_fooiknop_op_nul_procent_met_eigen_rubriek(self) -> None:
        self._kassa()
        preset = geld.enable_tip(tenant=self.tenant, actor=self.user)
        self.assertEqual(preset.name, "Fooi")
        self.assertEqual(preset.vat_category.rate, Decimal("0"))
        facts = setup_facts(self.tenant)
        self.assertEqual(facts.tip_category, preset.ledger_category)
        self.assertFalse(facts.tip_shared)
        self.assertTrue(ActivityLog.objects.filter(tenant=self.tenant, action="tip_enabled"))

    def test_twee_keer_aanzetten_geeft_een_knop(self) -> None:
        self._kassa()
        geld.enable_tip(tenant=self.tenant, actor=self.user)
        geld.enable_tip(tenant=self.tenant, actor=self.user)
        self.assertEqual(FreeLinePreset.objects.for_tenant(self.tenant).count(), 1)

    def test_zonder_kassa_niets_aangemaakt(self) -> None:
        with self.assertRaises(geld.MoneyRefused):
            geld.enable_tip(tenant=self.tenant, actor=self.user)
        self.assertFalse(FreeLinePreset.objects.exists())

    def test_gedeelde_rubriek_geweigerd(self) -> None:
        self._kassa()
        ProductCategory.objects.create(
            tenant=self.tenant, name="Drinkgeld-artikel", ledger_category=geld.TIP_LEDGER
        )
        with self.assertRaises(geld.MoneyRefused):
            geld.enable_tip(tenant=self.tenant, actor=self.user)
        self.assertFalse(FreeLinePreset.objects.exists())

    def test_uitzetten_zet_de_knop_uit(self) -> None:
        self._kassa()
        geld.enable_tip(tenant=self.tenant, actor=self.user)
        self.assertTrue(geld.disable_tip(tenant=self.tenant, actor=self.user))
        self.assertEqual(setup_facts(self.tenant).tip_category, "")
        self.assertTrue(ActivityLog.objects.filter(tenant=self.tenant, action="tip_disabled"))

    def test_aan_uit_aan_zet_dezelfde_knop_weer_aan(self) -> None:
        self._kassa()
        first = geld.enable_tip(tenant=self.tenant, actor=self.user)
        geld.disable_tip(tenant=self.tenant, actor=self.user)
        again = geld.enable_tip(tenant=self.tenant, actor=self.user)
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(FreeLinePreset.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(setup_facts(self.tenant).tip_category, geld.TIP_LEDGER)

    def test_andere_bakkerij_ongemoeid(self) -> None:
        self._kassa()
        geld.enable_tip(tenant=self.tenant, actor=self.user)
        self.assertEqual(setup_facts(self.other_tenant).tip_category, "")


class BitcoinTests(GeldBase):
    def test_ja_bitcoin_zet_bitcoin_aan_en_zegt_of_de_wallet_gekoppeld_is(self) -> None:
        linked = geld.enable_bitcoin(tenant=self.tenant, actor=self.user)
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.bitcoin_enabled)
        self.assertFalse(linked)
        self.assertTrue(ActivityLog.objects.filter(tenant=self.tenant, action="bitcoin_enabled"))

    def test_uitzetten(self) -> None:
        geld.enable_bitcoin(tenant=self.tenant, actor=self.user)
        geld.disable_bitcoin(tenant=self.tenant, actor=self.user)
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.bitcoin_enabled)
        self.assertTrue(ActivityLog.objects.filter(tenant=self.tenant, action="bitcoin_disabled"))
