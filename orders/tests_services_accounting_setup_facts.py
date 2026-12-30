"""Wat de inrichtkaart over de bakkerij weet: fooi-knop, verkoop op 0%, CCV-terminal."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import TwoTenantTestCase
from orders.models import FreeLinePreset
from orders.services.accounting_setup_facts import SetupFacts, setup_facts
from payments.models import TenantPaymentSettings
from products.models import ProductCategory, VatCategory


class SetupFactsTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.nul = VatCategory.objects.create(
            tenant=self.tenant, name="Nul", slug="nul", rate=Decimal("0.0000")
        )

    def _preset(self, name: str, ledger: str, vat: VatCategory | None = None) -> FreeLinePreset:
        return FreeLinePreset.objects.create(
            tenant=self.tenant, name=name, vat_category=vat or self.nul, ledger_category=ledger
        )

    def test_bakkerij_zonder_bijzonderheden_vraagt_niets_extra(self) -> None:
        self.assertEqual(setup_facts(self.tenant), SetupFacts())

    def test_actieve_fooi_knop_op_nul_procent_geeft_de_rubriek(self) -> None:
        self._preset("Fooi", "9900")
        facts = setup_facts(self.tenant)
        self.assertEqual(
            (facts.tip_category, facts.tip_shared, facts.zero_rate), ("9900", False, False)
        )

    def test_uitgezette_fooi_knop_en_fooi_knop_met_btw_tellen_niet(self) -> None:
        knop = self._preset("Fooi", "9900", self.vat_laag)
        self.assertEqual(setup_facts(self.tenant).tip_category, "")
        knop.vat_category = self.nul
        knop.is_active = False
        knop.save()
        self.assertEqual(setup_facts(self.tenant).tip_category, "")

    def test_rubriek_gedeeld_met_productcategorie_of_andere_knop(self) -> None:
        self._preset("Fooi", "9900")
        categorie = ProductCategory.objects.create(
            tenant=self.tenant, name="IJs", slug="ijs", ledger_category="9900"
        )
        self.assertTrue(setup_facts(self.tenant).tip_shared)
        categorie.delete()
        self._preset("Diversen 9%", "9900", self.vat_laag)
        self.assertTrue(setup_facts(self.tenant).tip_shared)

    def test_andere_knop_op_nul_procent_maakt_de_nul_rij_verplicht(self) -> None:
        self._preset("Fooi", "9900")
        self.assertFalse(setup_facts(self.tenant).zero_rate)
        self._preset("Statiegeld", "8500")
        self.assertTrue(setup_facts(self.tenant).zero_rate)

    def test_ccv_sleutel_maakt_de_ccv_rekening_nodig(self) -> None:
        self.assertFalse(setup_facts(self.tenant).ccv)
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key="sleutel")
        self.assertTrue(setup_facts(self.tenant).ccv)

    def test_pin_vandaag_sleutel_maakt_de_ccv_rekening_ook_nodig(self) -> None:
        """Pin Vandaag boekt in dezelfde groep "ccv" als CCV (ADR-0020, COMMIT_21)."""
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(pinvandaag_api_key="pv")
        self.assertTrue(setup_facts(self.tenant).ccv)

    def test_feiten_van_een_andere_bakkerij_tellen_niet_mee(self) -> None:
        andere_nul = VatCategory.objects.create(
            tenant=self.other_tenant, name="Nul", slug="nul", rate=Decimal("0.0000")
        )
        FreeLinePreset.objects.create(
            tenant=self.other_tenant, name="Fooi", vat_category=andere_nul, ledger_category="9900"
        )
        TenantPaymentSettings.objects.filter(tenant=self.other_tenant).update(ccv_api_key="x")
        self.assertEqual(setup_facts(self.tenant), SetupFacts())
