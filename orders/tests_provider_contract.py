"""De afspraak per boekhoudpakket (ADR-0022): register, capabilities en de weg door de sync."""

from __future__ import annotations

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.providers.contract import AccountingProvider, Capabilities
from orders.services.providers.registry import provider_for, uses_contract


class RegisterTests(MadeFlowTestCase):
    def _config(self, provider: str) -> AccountingConfig:
        return AccountingConfig(tenant=self.tenant, provider=provider, is_active=True)

    def test_exact_vult_de_afspraak_in(self) -> None:
        provider = provider_for(self._config("exact"))
        self.assertIsInstance(provider, AccountingProvider)
        self.assertEqual(provider.name, "exact")

    def test_onbekend_pakket_is_fail_closed(self) -> None:
        with self.assertRaises(AccountingSyncError):
            provider_for(self._config("onbekend"))

    def test_moneybird_loopt_nog_via_zijn_eigen_takken(self) -> None:
        self.assertTrue(uses_contract("exact"))
        self.assertTrue(uses_contract("snelstart"))
        self.assertFalse(uses_contract("moneybird"))

    def test_wat_niet_gebouwd_is_staat_uit(self) -> None:
        self.assertEqual(Capabilities(), Capabilities(setup_steps=(), read_back=False))
        caps = provider_for(self._config("exact")).capabilities
        self.assertTrue(caps.read_back)
        self.assertFalse(provider_for(self._config("snelstart")).capabilities.read_back)
        self.assertTrue(caps.open_invoices)  # betaald per bank, COMMIT_15
        self.assertFalse(caps.unprocessed)

    def test_niet_ondersteunde_functie_weigert_met_uitleg(self) -> None:
        provider = provider_for(self._config("exact"))
        with self.assertRaises(AccountingSyncError) as ctx:
            provider.unprocessed_count(self._config("exact"))
        self.assertIn("nog niet ondersteund", str(ctx.exception))

    def test_dagomzet_gaat_voor_exact_alleen_vanaf_de_boekingenlijst(self) -> None:
        config = self._config("exact")
        provider = provider_for(config)
        self.assertTrue(provider.capabilities.daily_revenue_from_list)
        with self.assertRaisesMessage(AccountingSyncError, "boekingenlijst"):
            provider.push_daily_revenue(config, {"date": "x"})
