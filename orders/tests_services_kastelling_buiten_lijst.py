"""Tellingen boeken bij een pakket buiten de boekingenlijst (PLAN_MONEYBIRD_KASTELLINGEN, keuze 1a)."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from core.test_base import MadeFlowTestCase
from kassa.tests_kastelling_model import TELMOMENT, maak_telling
from orders.management.commands.generate_daily_revenue import Command as NightRun
from orders.models import AccountingConfig
from orders.services import accounting_delivery_kastelling as dk
from orders.services.accounting_entries_kastelling import _in_scope
from orders.services.accounting_list_report_delivery import delivery_lines
from orders.services.providers import registry
from orders.tests_services_accounting_delivery_kastelling import _Pakket

DELIVER = "orders.services.accounting_delivery_kastelling.deliver_kastellingen"
NIGHT_DATE = "orders.management.commands.generate_daily_revenue.date"


class _Base(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            list_from=date(2026, 7, 1),
            tellingen_vanaf=TELMOMENT - timedelta(days=1),
        )
        self.telling = maak_telling(self.tenant)
        self.pakket = _Pakket()

    def _register(self) -> None:
        registered = patch.dict(registry._CASH_COUNTS, {"moneybird": self.pakket})
        registered.start()
        self.addCleanup(registered.stop)


class BooksTellingenTests(_Base):
    def test_moneybird_blijft_buiten_de_afspraak(self) -> None:
        self._register()
        self.assertFalse(registry.uses_contract("moneybird"))
        self.assertIs(registry.cash_count_provider_for(self.config), self.pakket)

    def test_zonder_eigen_tellingen_boekt_een_pakket_niets(self) -> None:
        cleared = patch.dict(registry._CASH_COUNTS, {}, clear=True)
        cleared.start()
        self.addCleanup(cleared.stop)
        self.assertFalse(dk.books_tellingen(self.config))
        self.assertEqual(dk.deliver_kastellingen(self.config), {"arrived": 0, "not_arrived": 0})
        self.assertEqual(dk.kastelling_lines(self.config), [])

    def test_met_eigen_tellingen_gaat_de_telling_mee(self) -> None:
        self._register()
        self.assertTrue(dk.books_tellingen(self.config))
        self.assertEqual(dk.deliver_kastellingen(self.config), {"arrived": 1, "not_arrived": 0})
        self.assertEqual(self.pakket.geboekt, 1)

    def test_zonder_ingangsdatum_niets_te_doen_en_niets_te_melden(self) -> None:
        self._register()
        self.config.list_from = None
        self.assertFalse(dk.books_tellingen(self.config))
        self.assertEqual(dk.tellingen_te_versturen(self.config, include_refused=True), [])

    def test_telling_van_voor_de_ingangsdatum_wacht_niet_eeuwig(self) -> None:
        self.config.list_from = date(2026, 7, 8)
        self.assertEqual(dk.tellingen_te_versturen(self.config, include_refused=True), [])
        self.assertFalse(_in_scope(self.config, self.telling))

    def test_onbekend_pakket_is_fail_closed(self) -> None:
        self.config.provider = "onbekend"
        self.assertFalse(dk.books_tellingen(self.config))


class NightRunTests(_Base):
    def _run(self, today: date) -> MagicMock:
        with (
            patch(NIGHT_DATE) as night_date,
            patch(DELIVER, return_value={"arrived": 0, "not_arrived": 0}) as deliver,
            patch.object(NightRun, "_retry_payments") as payments,
        ):
            night_date.today.return_value = today
            NightRun()._sync_pending(self.tenant, dry_run=False)
        self.payments = payments
        return deliver

    def test_ook_op_een_dag_zonder_dagomzet_gaan_de_tellingen(self) -> None:
        self.config.sync_frequency = "monthly"
        self.config.save(update_fields=["sync_frequency"])
        deliver = self._run(date(2026, 7, 8))
        deliver.assert_called_once()
        self.payments.assert_not_called()  # ongewijzigd: geen herkansing op een overgeslagen dag

    def test_gewone_nacht_stuurt_de_tellingen_na_de_dagomzet(self) -> None:
        self._run(date(2026, 7, 8)).assert_called_once()
        self.payments.assert_called_once()

    def test_tellingen_krijgen_de_koppeling_zoals_hij_nu_in_de_database_staat(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(credentials={"vers": True})
        with patch(DELIVER, return_value={"arrived": 0, "not_arrived": 0}) as deliver:
            NightRun()._deliver_kastellingen(self.tenant)
        self.assertEqual(deliver.call_args.args[0].credentials, {"vers": True})

    def test_uit_is_uit(self) -> None:
        self.config.sync_frequency = "off"
        self.config.save(update_fields=["sync_frequency"])
        self._run(date(2026, 7, 8)).assert_not_called()


class ReportTests(_Base):
    def test_niet_aangekomen_telling_staat_in_het_verslag(self) -> None:
        self._register()
        self.pakket.fout = RuntimeError("time-out")
        dk.deliver_kastellingen(self.config)
        lines = delivery_lines(self.tenant, self.config)
        self.assertEqual(len(lines), 1)
        self.assertIn("onbekend", lines[0])

    def test_zonder_eigen_tellingen_of_met_koppeling_uit_geen_regels(self) -> None:
        with patch.dict(registry._CASH_COUNTS, {}, clear=True):
            self.assertEqual(delivery_lines(self.tenant, self.config), [])
        self._register()
        self.config.is_active = False
        self.assertEqual(delivery_lines(self.tenant, self.config), [])

    def test_handmatig_is_een_regel_met_het_aantal(self) -> None:
        self._register()
        self.config.sync_frequency = "off"
        self.assertEqual(
            delivery_lines(self.tenant, self.config),
            ["Versturen staat op handmatig; 1 kastellingen wachten."],
        )
