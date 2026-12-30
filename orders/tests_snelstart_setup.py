"""Tests for SnelStart metadata-fetch (connect) + BTW-cache lookup."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.urls import reverse

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.accounting_snelstart_setup import fetch_ledger_accounts, fetch_metadata
from orders.services.providers.snelstart import _map_vat_code


def _fake_config(credentials: dict[str, Any]) -> Any:
    """Lichtgewicht config-stub; _map_vat_code leest alleen `.credentials`."""
    return SimpleNamespace(credentials=credentials)


class FetchMetadataTests(MadeFlowTestCase):
    """fetch_metadata doet 3 GETs en is fail-closed bij een mislukte call."""

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "primary_key": "pk-test",
                "client_key": "ck-test",
                "bearer_token": "bt-test",
                "bearer_token_expires_at": int(time.time()) + 100_000,
            },
        )

    @patch("orders.services.providers.snelstart.requests.request")
    def test_fetches_four_collections(self, mock_request: MagicMock) -> None:
        """4 GETs (companyInfo, btwtarieven, grootboeken, dagboeken) -> dict met 4 keys."""
        mock_request.side_effect = [
            MagicMock(
                status_code=200,
                json=lambda: {
                    "administratieIdentifier": "adm-1",
                    "administratieNaam": "Test Bakkerij",
                },
            ),
            MagicMock(status_code=200, json=lambda: [{"id": "btw-1", "btwPercentage": 21.0}]),
            MagicMock(status_code=200, json=lambda: [{"id": "gb-1", "nummer": "8000"}]),
            MagicMock(status_code=200, json=lambda: [{"id": "dg-1", "soort": "Kas"}]),
        ]

        result = fetch_metadata(self.config)

        self.assertEqual(mock_request.call_count, 4)
        self.assertEqual(len(result["administrations"]), 1)
        self.assertEqual(len(result["tax_rates"]), 1)
        self.assertEqual(len(result["ledger_accounts"]), 1)
        endpoints = [call.args[1] for call in mock_request.call_args_list]
        self.assertTrue(endpoints[0].endswith("/companyInfo"))
        self.assertEqual(result["administrations"], [{"id": "adm-1", "naam": "Test Bakkerij"}])
        self.assertTrue(endpoints[1].endswith("/btwtarieven"))
        self.assertTrue(endpoints[2].endswith("/grootboeken"))
        self.assertTrue(endpoints[3].endswith("/dagboeken"))
        self.assertEqual(len(result["journals"]), 1)

    @patch("orders.services.providers.snelstart._fetch_bearer_token", return_value="fresh")
    @patch("orders.services.providers.snelstart.requests.request")
    def test_failed_call_raises(self, mock_request: MagicMock, _mock_fetch: MagicMock) -> None:
        """Tweede GET faalt (401, ook na retry) -> raised, geen returnwaarde."""
        mock_request.side_effect = [
            MagicMock(status_code=200, json=lambda: {"administratieIdentifier": "adm-1"}),  # ok
            MagicMock(status_code=401, text="unauthorized"),  # btwtarieven faalt
            MagicMock(status_code=401, text="unauthorized"),  # retry faalt ook
        ]
        with self.assertRaises(AccountingSyncError):
            fetch_metadata(self.config)

    @patch("orders.services.providers.snelstart.requests.request")
    def test_company_info_without_administration_raises(self, mock_request: MagicMock) -> None:
        """Geen administratie bij de sleutel -> fout, geen lege lijst die als 'gekoppeld' geldt."""
        mock_request.side_effect = [MagicMock(status_code=200, json=lambda: {})]
        with self.assertRaises(AccountingSyncError):
            fetch_metadata(self.config)


class FetchLedgerAccountsTests(MadeFlowTestCase):
    """fetch_ledger_accounts haalt alleen /grootboeken op en cachet ledger_accounts_cache."""

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "primary_key": "pk-test",
                "client_key": "ck-test",
                "bearer_token": "bt-test",
                "bearer_token_expires_at": int(time.time()) + 100_000,
            },
        )

    @patch("orders.services.providers.snelstart.requests.request")
    def test_writes_snelstart_cache_key_and_returns(self, mock_request: MagicMock) -> None:
        """Eén GET op /grootboeken; schrijft de SnelStart-cache-key, niet ledger_accounts."""
        mock_request.return_value = MagicMock(
            status_code=200,
            json=lambda: [
                {"id": "gb-1", "nummer": "8000", "omschrijving": "Omzet"},
                {"id": "gb-2", "nummer": "1300", "omschrijving": "Debiteuren"},
            ],
        )
        # Mapping vooraf gevuld: bewijst dat de fetch hem byte-voor-byte laat staan.
        self.config.credentials["ledger_accounts_mapping"] = {"8000": "bestaand-id"}

        result = fetch_ledger_accounts(self.config)

        self.assertEqual(mock_request.call_count, 1)
        self.assertTrue(mock_request.call_args_list[0].args[1].endswith("/grootboeken"))
        self.assertEqual(len(self.config.credentials["ledger_accounts_cache"]), 2)
        # NIET de Moneybird/Exact-key, en de mapping onaangeroerd.
        self.assertNotIn("ledger_accounts", self.config.credentials)
        self.assertEqual(len(result), 2)
        self.assertEqual(
            self.config.credentials["ledger_accounts_mapping"], {"8000": "bestaand-id"}
        )

    @patch("orders.services.providers.snelstart._fetch_bearer_token", return_value="fresh")
    @patch("orders.services.providers.snelstart.requests.request")
    def test_failed_call_raises_no_cache(
        self, mock_request: MagicMock, _mock_fetch: MagicMock
    ) -> None:
        """Fail-closed: een mislukte GET (401, ook na retry) -> raised, geen cache."""
        mock_request.side_effect = [
            MagicMock(status_code=401, text="unauthorized"),
            MagicMock(status_code=401, text="unauthorized"),
        ]
        with self.assertRaises(AccountingSyncError):
            fetch_ledger_accounts(self.config)
        self.assertNotIn("ledger_accounts_cache", self.config.credentials)


class MapVatCodeTests(MadeFlowTestCase):
    """_map_vat_code leest uit tax_rates_cache; fail-closed zonder cache/match."""

    CACHE = [
        {"id": "btw-geen", "btwSoort": "Geen", "btwPercentage": 0.0},
        {"id": "btw-laag", "btwSoort": "Laag", "btwPercentage": 9.0},
        {"id": "btw-hoog", "btwSoort": "Hoog", "btwPercentage": 21.0},
    ]

    def test_lookup_fraction_format(self) -> None:
        config = _fake_config({"tax_rates_cache": self.CACHE})
        self.assertEqual(_map_vat_code(config, "0.21"), "Hoog")
        self.assertEqual(_map_vat_code(config, "0.09"), "Laag")

    def test_lookup_percentage_format(self) -> None:
        config = _fake_config({"tax_rates_cache": self.CACHE})
        self.assertEqual(_map_vat_code(config, "21.0"), "Hoog")
        self.assertEqual(_map_vat_code(config, "0.00"), "Geen")

    def test_no_cache_raises(self) -> None:
        config = _fake_config({})
        with self.assertRaises(AccountingSyncError):
            _map_vat_code(config, "0.21")

    def test_unknown_rate_raises(self) -> None:
        config = _fake_config({"tax_rates_cache": self.CACHE})
        with self.assertRaises(AccountingSyncError):
            _map_vat_code(config, "0.06")  # 6% zit niet in de cache

    def test_cache_is_per_tenant(self) -> None:
        """Tenant A's cache mag B niet beïnvloeden: aparte configs, aparte lookups."""
        config_a = _fake_config(
            {"tax_rates_cache": [{"btwSoort": "Hoog-A", "btwPercentage": 21.0}]}
        )
        config_b = _fake_config(
            {"tax_rates_cache": [{"btwSoort": "Hoog-B", "btwPercentage": 21.0}]}
        )
        self.assertEqual(_map_vat_code(config_a, "0.21"), "Hoog-A")
        self.assertEqual(_map_vat_code(config_b, "0.21"), "Hoog-B")


@override_settings(SNELSTART_PRIMARY_KEY="pk-platform")
class SnelstartConnectViewTests(MadeFlowTestCase):
    """Connect-view cached metadata in credentials na succesvolle fetch."""

    @patch("orders.services.accounting_snelstart_setup.fetch_metadata")
    def test_connect_caches_metadata(self, mock_fetch: MagicMock) -> None:
        mock_fetch.return_value = {
            "administrations": [{"id": "adm-1", "naam": "Test Bakkerij"}],
            "tax_rates": [{"id": "btw-1", "btwPercentage": 21.0}],
            "ledger_accounts": [{"id": "gb-1"}, {"id": "gb-2"}],
        }

        resp = self.client.post(
            reverse("orders:accounting_snelstart_connect"),
            {"maatwerksleutel": "ck-x"},
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["admin_count"], 1)
        self.assertEqual(data["tax_rate_count"], 1)
        self.assertEqual(data["ledger_count"], 2)
        self.assertEqual(data["default_admin_name"], "Test Bakkerij")

        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertEqual(len(config.credentials["administrations_cache"]), 1)
        self.assertEqual(len(config.credentials["tax_rates_cache"]), 1)
        self.assertEqual(len(config.credentials["ledger_accounts_cache"]), 2)
        self.assertIn("metadata_fetched_at", config.credentials)
        # Bij precies 1 administratie wordt die meteen vastgelegd.
        self.assertEqual(config.credentials["selected_admin_id"], "adm-1")
        self.assertTrue(config.is_active)

    @patch("orders.services.accounting_snelstart_setup.fetch_metadata")
    def test_connect_failure_writes_no_cache(self, mock_fetch: MagicMock) -> None:
        """Mislukte fetch -> success False, geen cache, niet actief."""
        mock_fetch.side_effect = AccountingSyncError("ongeldige sleutel", status_code=401)

        resp = self.client.post(
            reverse("orders:accounting_snelstart_connect"),
            {"maatwerksleutel": "ck-x"},
        )

        self.assertEqual(resp.status_code, 400)
        data = resp.json()
        self.assertFalse(data["success"])
        self.assertEqual(data["error_key"], "invalid_key")

        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertNotIn("tax_rates_cache", config.credentials)
        self.assertFalse(config.is_active)

    @patch("orders.services.accounting_snelstart_setup.fetch_metadata")
    def test_connect_auto_matches_ledger_accounts(self, mock_fetch: MagicMock) -> None:
        """COMMIT_4: connect draait _auto_match_ledger_accounts, net als Moneybird/Exact.

        SnelStart-grootboek = {id, nummer}; match op rubrieknummer (ledger_category)
        -> value = SnelStart-id in ledger_accounts_mapping.
        """
        from products.models import ProductCategory

        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8000"
        )
        mock_fetch.return_value = {
            "administrations": [{"id": "adm-1", "naam": "Test Bakkerij"}],
            "tax_rates": [{"id": "btw-1", "btwPercentage": 21.0}],
            "ledger_accounts": [
                {"id": "gb-1", "nummer": "8000"},
                {"id": "gb-2", "nummer": "8001"},
            ],
        }

        resp = self.client.post(
            reverse("orders:accounting_snelstart_connect"),
            {"maatwerksleutel": "ck-x"},
        )

        self.assertEqual(resp.status_code, 200)
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertEqual(config.credentials["ledger_accounts_mapping"], {"8000": "gb-1"})

    @patch("orders.services.accounting_snelstart_setup.fetch_metadata")
    def test_connect_no_matching_categories_empty_mapping(self, mock_fetch: MagicMock) -> None:
        """Geen matchend rubrieknummer -> lege mapping (geen willekeurige koppeling),
        connect slaagt nog steeds."""
        from products.models import ProductCategory

        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="9999"
        )
        mock_fetch.return_value = {
            "administrations": [{"id": "adm-1", "naam": "Test Bakkerij"}],
            "tax_rates": [{"id": "btw-1", "btwPercentage": 21.0}],
            "ledger_accounts": [{"id": "gb-1", "nummer": "8000"}],
        }

        resp = self.client.post(
            reverse("orders:accounting_snelstart_connect"),
            {"maatwerksleutel": "ck-x"},
        )

        self.assertEqual(resp.status_code, 200)
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertEqual(config.credentials.get("ledger_accounts_mapping", {}), {})
        self.assertTrue(config.is_active)
