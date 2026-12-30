"""COMMIT_6k: de balk op de inrichtkaart en de knoppen voor de dagen van tussendoor."""

from __future__ import annotations

from django.urls import reverse

from orders.forms_accounting_setup import ReconnectGapForm
from orders.services.accounting_reconnect_gap import GAP_KEY
from orders.services.providers.contract import Capabilities
from orders.tests_services_accounting_reconnect_gap import GapBase


class SchermTests(GapBase):
    def test_balk_toont_dagen_en_knoppen(self) -> None:
        self.plug.capabilities = Capabilities(
            daily_revenue_from_list=True, invoices=True, setup_steps=("startdatum",)
        )
        self.plug.setup_state = lambda config: {}  # type: ignore[attr-defined]
        self._gap()
        page = self.client.get(reverse("core:settings_tab", kwargs={"tab": "boekhouding"}))
        self.assertContains(page, 'data-testid="tussendoor"')
        self.assertContains(page, "€\u00a0109,00")
        self.assertContains(page, "Die boekt mijn boekhouder zelf")

    def test_knop_zelf_boeken(self) -> None:
        between = self._gap()
        url = reverse("orders:accounting_reconnect_gap")
        response = self.client.post(url, {"keuze": "zelf"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._status(between), "self_booked")

    def test_onzin_legt_niets_vast(self) -> None:
        between = self._gap()
        self.client.post(reverse("orders:accounting_reconnect_gap"), {"keuze": "ja"})
        self.assertEqual(self._status(between), "pending")
        self.config.refresh_from_db()
        self.assertIn(GAP_KEY, self.config.credentials)

    def test_formulier(self) -> None:
        self.assertTrue(ReconnectGapForm({"keuze": "sturen"}, tenant=self.tenant).is_valid())
        self.assertFalse(ReconnectGapForm({"keuze": ""}, tenant=self.tenant).is_valid())
