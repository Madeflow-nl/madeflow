"""COMMIT_6l: de schermen na de koude blik over 6k (keuze eigenaar 29 nov: 3a 4a)."""

from __future__ import annotations

from datetime import date

from django.urls import reverse

from orders.tests_services_accounting_packages import PackagesBase
from orders.tests_services_accounting_reconnect_gap import GapBase
from orders.tests_services_accounting_scope import _invoice


class BetalingOpDeControlepaginaTests(PackagesBase):
    def test_de_pagina_toont_de_betaling(self) -> None:
        _invoice(self.tenant, "2027-0009", date(2027, 1, 8), accounting_sync_status="synced",
                 accounting_payment_status="self_booked")  # fmt: skip
        self.client.force_login(self.user)
        html = self.client.get(reverse("orders:boekhouding_controle")).content.decode()
        self.assertIn("Betaling van factuur 2027-0009 van", html)


class StuurZeTests(GapBase):
    def test_stuur_ze_belooft_geen_nacht(self) -> None:
        self._gap()
        page = self.client.post(
            reverse("orders:accounting_reconnect_gap"), {"keuze": "sturen"}, follow=True
        )
        self.assertContains(page, "De 1 dagen gaan mee met de volgende verzending.")
