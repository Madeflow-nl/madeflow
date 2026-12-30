"""Tests: het formulier voor de afrekenkeuze."""

from __future__ import annotations

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.forms_settlement import OrderSettlementForm
from orders.models import NoRevenueReason
from orders.services import order_settlement as settlement


class OrderSettlementFormTests(MadeFlowTestCase):
    def _form(self, **data: str) -> OrderSettlementForm:
        return OrderSettlementForm(data, tenant=self.tenant)

    def test_betaalkeuzes_hebben_geen_reden_nodig(self) -> None:
        for keuze in (settlement.CHOICE_CASH, settlement.CHOICE_PIN, settlement.CHOICE_ON_ACCOUNT):
            with self.subTest(keuze=keuze):
                self.assertTrue(self._form(settlement_choice=keuze).is_valid())

    def test_geen_omzet_met_reden_of_toelichting(self) -> None:
        reden = settlement.reasons_for(self.tenant).get(name="Gift")
        met_reden = self._form(settlement_choice="no_revenue", settlement_reason=str(reden.pk))
        self.assertTrue(met_reden.is_valid())
        self.assertEqual(met_reden.cleaned_data["settlement_reason"], reden)
        met_tekst = self._form(settlement_choice="no_revenue", settlement_note=" Proefbrood ")
        self.assertTrue(met_tekst.is_valid())
        self.assertEqual(met_tekst.cleaned_data["settlement_note"], "Proefbrood")

    def test_geen_omzet_zonder_reden_en_toelichting_is_ongeldig(self) -> None:
        self.assertFalse(
            self._form(settlement_choice="no_revenue", settlement_note="  ").is_valid()
        )

    def test_onbekende_keuze_en_ontbrekende_keuze_zijn_ongeldig(self) -> None:
        self.assertFalse(self._form(settlement_choice="weet-niet").is_valid())
        self.assertFalse(self._form().is_valid())

    def test_reden_van_andere_bakkerij_of_uitgezet_is_geen_keuze(self) -> None:
        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere")
        vreemd = NoRevenueReason.objects.create(tenant=andere, name="Gift elders")
        uit = NoRevenueReason.objects.create(tenant=self.tenant, name="Oud", is_active=False)
        for reden in (vreemd, uit):
            with self.subTest(reden=reden.name):
                form = self._form(settlement_choice="no_revenue", settlement_reason=str(reden.pk))
                self.assertFalse(form.is_valid())

    def test_te_lange_toelichting_is_ongeldig(self) -> None:
        self.assertFalse(
            self._form(settlement_choice="no_revenue", settlement_note="x" * 256).is_valid()
        )
