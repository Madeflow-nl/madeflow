"""Boekhoudwizard, aanvullingen van Remco (1 dec 2026): boekjaar (COMMIT_7b3).

Dagboek aanmaken is vervallen sinds PLAN_EXACT_KASBOEK: de kassadag gaat in het kasboek.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest import mock

from django.urls import NoReverseMatch, reverse

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.services.setup_wizard import registry
from orders.services.setup_wizard.contract import PeriodPlug
from orders.tests_exact_fixtures import DIVISION, attach_token_chain, with_setup

_URL = reverse("orders:setup_wizard")
_ROWS = "orders.services.setup_wizard.exact_plug.client.get_rows_or_no_access"


class ExactExtrasBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="exact", answers={})
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
            books_from=date(2027, 1, 1),
        )
        attach_token_chain(self.config)
        with_setup(self.config)


class NoJournalCreationTests(ExactExtrasBase):
    def test_de_dagboekstap_maakt_geen_dagboek_meer_aan(self) -> None:
        self.assertNotContains(self.client.get(f"{_URL}?step=5"), "Maak het dagboek aan")
        with self.assertRaises(NoReverseMatch):
            reverse("orders:setup_wizard_create_journal")


class FinancialYearTests(ExactExtrasBase):
    def _save_start(self) -> Any:
        return self.client.post(f"{_URL}?step=4", {"books_from": "2027-01-01"}, follow=True)

    def test_boekjaar_bestaat_niet_geeft_een_waarschuwing(self) -> None:
        with mock.patch(_ROWS, return_value=[]):
            resp = self._save_start()
        self.assertContains(resp, "Boekjaar 2027 bestaat nog niet in Exact")
        self.assertEqual(
            AccountingSetupDraft.objects.get(tenant=self.tenant).answers["books_from"], "2027-01-01"
        )

    def test_boekjaar_bestaat(self) -> None:
        with mock.patch(_ROWS, return_value=[{"FinYear": 2027}]) as rows:
            resp = self._save_start()
        self.assertNotContains(resp, "bestaat nog niet")
        self.assertIn("StartDate le datetime'2027-01-01'", rows.call_args.args[1])

    def test_niet_te_lezen_zegt_dat_ook(self) -> None:
        with mock.patch(_ROWS, side_effect=AccountingSyncError("geen rechten")):
            resp = self._save_start()
        self.assertContains(resp, "kon de boekjaren in Exact niet lezen")

    def test_alleen_exact_doet_mee(self) -> None:
        self.assertIsInstance(registry.plug_for("exact"), PeriodPlug)
        self.assertNotIsInstance(registry.plug_for("snelstart"), PeriodPlug)
