"""Ontkoppelen laat de inrichting van Exact staan; opnieuw koppelen aan dezelfde administratie houdt hem.

Gevonden 29 nov 2026 (proef op de feature-server, scenario 6) en 1 dec 2026 (proef met de
productie-app op customers): na ontkoppelen en opnieuw koppelen ontbraken alle keuzes van de
inrichtkaart, omdat ontkoppelen alle sleutels wiste. Een andere administratie wist ze nog steeds.
"""

from __future__ import annotations

from orders.models import AccountingConfig
from orders.services import exact_connect
from orders.services.accounting_disconnect import disconnect, has_live_keys
from orders.tests_services_accounting_delivery_wiring import WiringBase

SETUP = {"revenue_journal": "92", "sales_journal": "70"}


class DisconnectKeepsSetupTests(WiringBase):
    def setUp(self) -> None:
        super().setUp()
        self.config.provider = "exact"
        self.config.credentials = {
            "division": "4645653",
            "division_bound": "4645653",
            "division_name": "Proefadministratie",
            "exact_setup": SETUP,
            "exact_journals": [{"code": "92"}],
            "access_token": "geheim",
            "refresh_token": "geheim",
        }
        self.config.save(update_fields=["provider", "credentials"])

    def _disconnect(self) -> AccountingConfig:
        disconnect(self.tenant, self.user)
        self.config.refresh_from_db()
        return self.config

    def test_inrichting_en_administratie_blijven_tokens_gaan_weg(self) -> None:
        creds = self._disconnect().credentials
        self.assertEqual(creds["exact_setup"], SETUP)
        self.assertEqual(creds["division_bound"], "4645653")
        for gone in ("access_token", "refresh_token", "division", "division_name"):
            self.assertNotIn(gone, creds)
        self.assertFalse(self.config.is_active)

    def test_tweede_klik_doet_niets(self) -> None:
        self._disconnect()
        self.assertFalse(has_live_keys(self.config))
        self.assertEqual(disconnect(self.tenant, self.user)["dagen"], 0)

    def test_moneybird_houdt_niets(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(
            provider="moneybird",
            credentials={"token": "x", "ledger_accounts_mapping": {"8001": "1"}},
        )
        self.assertEqual(self._disconnect().credentials, {})

    def test_opnieuw_koppelen_aan_dezelfde_administratie_houdt_de_inrichting(self) -> None:
        config = self._disconnect()
        exact_connect._bind(config, {"code": "4645653", "name": "Proefadministratie"})
        self.assertEqual(config.credentials["exact_setup"], SETUP)
        self.assertEqual(config.credentials["division"], "4645653")

    def test_een_andere_administratie_wist_de_inrichting(self) -> None:
        config = self._disconnect()
        exact_connect._bind(config, {"code": "1234567", "name": "Andere zaak"})
        self.assertNotIn("exact_setup", config.credentials)
        self.assertEqual(config.credentials["division_bound"], "1234567")
