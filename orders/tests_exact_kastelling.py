"""Exact Online: een kastelling als kasboeking (PLAN_EXACT_KASBOEK COMMIT_3)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core.cache import cache

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from kassa.tests_kastelling_model import TELMOMENT, maak_telling
from orders.models import AccountingConfig
from orders.models.invoice_receipt import CASH_COUNT_NUMBER_BASE
from orders.services.accounting_entries_kastelling import record_kastelling_entry
from orders.services.accounting_setup_facts import SetupFacts
from orders.services.providers import exact_kastelling as ek
from orders.services.providers import exact_setup
from orders.services.providers.exact_provider import ExactProvider
from orders.tests_exact_fixtures import (
    DIVISION,
    GL,
    GUID_A,
    attach_token_chain,
    rows_as_list,
    rows_as_results,
    with_setup,
)


class ExactKastellingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
            list_from=date(2026, 7, 1),
            tellingen_vanaf=TELMOMENT - timedelta(days=1),
        )
        attach_token_chain(self.config)
        with_setup(self.config)
        creds = self.config.credentials
        creds[exact_setup.SETUP_KEY] = creds[exact_setup.SETUP_KEY] | {
            ek.KRUISPOSTEN_KEY: GL["1295"],
            ek.KASVERSCHIL_KEY: GL["1296"],
        }
        self.config.save(update_fields=["credentials"])
        self.telling = maak_telling(self.tenant)  # afdracht 500, verschil -12,35

    def _entry(self) -> Any:
        result = record_kastelling_entry(self.telling)
        assert result.entry is not None
        return result.entry

    def test_afdracht_en_tekort_gaan_de_kas_uit_zonder_regel_op_de_kas(self) -> None:
        booking = ek.build(self.config, self._entry())
        regels = {r["GLAccount"]: r["AmountFC"] for r in booking.payload["CashEntryLines"]}
        self.assertEqual(regels, {GL["1295"]: "-500.00", GL["1296"]: "-12.35"})
        # De kas daalt met afdracht plus tekort: het saldo van de kasboeking.
        self.assertEqual(sum(booking.amounts.values(), Decimal(0)), Decimal("-512.35"))
        self.assertEqual(set(booking.payload), {"JournalCode", "CashEntryLines"})
        mark = f"[MFK {self.telling.pk}]"
        self.assertEqual(booking.label, mark)
        self.assertTrue(
            all(r["Description"].endswith(mark) for r in booking.payload["CashEntryLines"])
        )

    def test_overschot_komt_de_kas_in(self) -> None:
        entry = self._entry()
        entry.content = {**entry.content, "afdracht": "0", "verschil": "3.10"}
        booking = ek.build(self.config, entry)
        self.assertEqual(
            {r["GLAccount"]: r["AmountFC"] for r in booking.payload["CashEntryLines"]},
            {GL["1296"]: "3.10"},
        )

    @patch("orders.services.providers.exact_client.requests.request")
    def test_zoekt_op_het_eigen_kenmerk(self, req: Any) -> None:
        booking = ek.build(self.config, self._entry())
        req.side_effect = [rows_as_results([]), rows_as_list([{"EntryID": GUID_A}])]
        self.assertIsNone(ek.find(self.config, booking))
        self.assertIn(
            f"substringof('[MFK {self.telling.pk}]',Description)", req.call_args_list[0].args[1]
        )

    def test_telling_van_een_andere_bakkerij_wordt_niet_geboekt(self) -> None:
        entry = self._entry()
        vreemd = AccountingConfig(
            tenant_id=self.tenant.pk + 1000, provider="exact", credentials=self.config.credentials
        )
        with self.assertRaisesMessage(AccountingSyncError, "andere bakkerij"):
            ek.build(vreemd, entry)

    def test_zonder_rekeningen_geen_telling_en_inrichting_toetst_de_keuze(self) -> None:
        self.assertEqual(ek.setup_missing(self.config), [])
        self.assertTrue(ExactProvider().cash_count_setup_missing(self.config) == [])
        setup = exact_setup.current_setup(self.config)
        del self.config.credentials[exact_setup.SETUP_KEY][ek.KASVERSCHIL_KEY]
        self.assertTrue(ek.setup_missing(self.config))
        fout = exact_setup._kasla_errors(
            {**setup, ek.KASVERSCHIL_KEY: GL["1000"]},
            {GL["1000"]: {"type": 10}},
            SetupFacts(),
        )
        self.assertTrue(fout)

    def test_dagomzet_mag_het_nummer_van_een_telling_nooit_krijgen(self) -> None:
        from types import SimpleNamespace

        from orders.services.providers.exact_daily_revenue import _checked_number

        regel = SimpleNamespace(tenant_id=self.tenant.pk, source=CASH_COUNT_NUMBER_BASE)
        with self.assertRaises(AccountingSyncError):
            _checked_number(self.config, regel)
