"""Service-laag-tests voor ``accounting_ledger_options``.

Los van ``tests_accounting_ledger.py`` (dat de editor/save-view dekt): hier staat
het gedrag van de service-functies zelf, op de plek die de service-test-coverage-
hook verwacht.
"""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.accounting_ledger_options import (
    BITCOIN_LEDGER_KEY,
    SYSTEM_LEDGER_KEY_SET,
    system_ledger_rows,
)


class SystemLedgerRowsBitcoinGateTests(MadeFlowTestCase):
    """De bitcoin-rij is opt-in per tenant, de save-allowlist blijft altijd heel."""

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )

    def test_bitcoin_rij_ontbreekt_bij_gewone_bakker(self) -> None:
        """Default: geen dode dropdown voor wie geen bitcoin aanbiedt."""
        keys = [r["key"] for r in system_ledger_rows(self.config)]
        self.assertNotIn(BITCOIN_LEDGER_KEY, keys)
        # De vaste drie blijven wel staan.
        self.assertEqual(keys, ["1300", "1600", "kas", "0000"])

    def test_bitcoin_rij_erbij_voor_bitcoin_bakker(self) -> None:
        keys = [r["key"] for r in system_ledger_rows(self.config, include_bitcoin=True)]
        self.assertIn(BITCOIN_LEDGER_KEY, keys)
        # Alleen de bitcoin-rij komt erbij; de rest schuift niet.
        self.assertEqual(
            [k for k in keys if k != BITCOIN_LEDGER_KEY], ["1300", "1600", "kas", "0000"]
        )

    def test_current_id_uit_opgeslagen_mapping(self) -> None:
        """Een al gekozen bitcoin-rekening komt terug als current_id."""
        self.config.credentials = {"ledger_accounts_mapping": {BITCOIN_LEDGER_KEY: "btc-rek"}}
        self.config.save(update_fields=["credentials"])
        rijen = {
            r["key"]: r["current_id"] for r in system_ledger_rows(self.config, include_bitcoin=True)
        }
        self.assertEqual(rijen[BITCOIN_LEDGER_KEY], "btc-rek")
        self.assertEqual(rijen["1300"], "")  # niet gekozen -> leeg

    def test_sleutel_blijft_in_de_allowlist(self) -> None:
        """UI-filter is per tenant; de save-view moet de sleutel altijd accepteren."""
        self.assertIn(BITCOIN_LEDGER_KEY, SYSTEM_LEDGER_KEY_SET)
