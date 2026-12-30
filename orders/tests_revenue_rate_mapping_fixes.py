"""Koude-blik-fix 4 (27 sep): omzet per btw-tarief is uit te zetten en overleeft herkoppelen."""

from __future__ import annotations

import json
from typing import Any

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.views.accounting_oauth import _auto_match_ledger_accounts
from products.models import ProductCategory


class RevenueRateMappingFixTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8001"
        )
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "ledger_accounts": [
                    {"id": "laag", "account_id": "8401", "name": "Omzet Laag 9%"},
                    {"id": "hoog", "account_id": "8400", "name": "Omzet Hoog 21%"},
                    {"id": "tussen", "account_id": "14555", "name": "Tussenrekening Mollie"},
                ],
                "ledger_accounts_mapping": {
                    "8001": "laag",
                    "omzet_9": "laag",
                    "omzet_21": "hoog",
                    "1300": "tussen",
                },
            },
        )

    def _post(self, payload: dict[str, str]) -> Any:
        return self.client.post(
            reverse("orders:accounting_save_ledger_mapping"),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_leegmaken_van_omzet_per_tarief_zet_hem_echt_uit(self) -> None:
        self.assertEqual(self._post({"omzet_9": "", "omzet_21": ""}).status_code, 200)
        self.config.refresh_from_db()
        mapping = self.config.credentials["ledger_accounts_mapping"]
        self.assertNotIn("omzet_9", mapping)
        self.assertNotIn("omzet_21", mapping)
        self.assertEqual(mapping["1300"], "tussen")  # andere systeemsleutels blijven bij leeg

    def test_leeg_1300_blijft_staan(self) -> None:
        self._post({"1300": ""})
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["ledger_accounts_mapping"]["1300"], "tussen")

    def test_herkoppelen_behoudt_bestaande_systeemkeuzes(self) -> None:
        accounts = [
            {"id": "laag", "account_id": "8401"},
            {"id": "hoog", "account_id": "8400"},
            {"id": "tussen", "account_id": "14555"},
        ]
        _auto_match_ledger_accounts(
            self.tenant, self.config, accounts, key_field="account_id", value_field="id"
        )
        mapping = self.config.credentials["ledger_accounts_mapping"]
        self.assertEqual(
            (mapping["omzet_9"], mapping["omzet_21"], mapping["1300"]), ("laag", "hoog", "tussen")
        )

    def test_herkoppelen_laat_verdwenen_rekening_vallen(self) -> None:
        _auto_match_ledger_accounts(
            self.tenant,
            self.config,
            [{"id": "laag", "account_id": "8401"}],
            key_field="account_id",
            value_field="id",
        )
        mapping = self.config.credentials["ledger_accounts_mapping"]
        self.assertEqual(mapping.get("omzet_9"), "laag")
        self.assertNotIn("omzet_21", mapping)
