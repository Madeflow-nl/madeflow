"""Tests for accounting settings UI and API endpoints."""

from __future__ import annotations

import json
from typing import Any
from unittest import skipIf
from unittest.mock import MagicMock, patch

from core.exceptions import AccountingSyncError
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingConfig
from orders.services.accounting_credentials import get_secret
from orders.services.accounting_ledger_refresh import refresh_ledger_accounts
from products.models import ProductCategory

# Boekhouding-tab-refactor + SnelStart-flow zijn WIP; deze tests wachten op het
# SnelStart B2B-partnerantwoord. Tracker 370810d2-3115-8177. Zet _SNELSTART_WIP op
# False en werk de tests bij zodra de Boekhouding-tab af is en SnelStart live.
_SNELSTART_WIP = True
_SNELSTART_WIP_REASON = "Boekhouding-tab/SnelStart-flow WIP, wacht op SnelStart (tracker 370810d2)"


class AccountingCardVisibilityTests(MadeFlowTestCase):
    """Test accounting card visibility based on accounting_enabled."""

    def test_card_hidden_when_disabled(self) -> None:
        self.tenant.accounting_enabled = False
        self.tenant.save(update_fields=["accounting_enabled"])
        resp = self.client.get("/settings/facturatie/")
        self.assertNotContains(resp, "Boekhoudkoppeling")

    @skipIf(_SNELSTART_WIP, _SNELSTART_WIP_REASON)
    def test_card_visible_when_enabled(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        resp = self.client.get("/settings/facturatie/")
        self.assertContains(resp, "Boekhoudkoppeling")


class AccountingDisconnectTests(MadeFlowTestCase):
    """Test disconnect endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"access_token": "secret"},
        )

    def test_disconnect_clears_credentials(self) -> None:
        # Webhook-token gevuld zodat de assertion zichtbaar bewijst dat disconnect 'm wist.
        self.config.webhook_token = "secret-token-xyz"
        self.config.save(update_fields=["webhook_token"])

        resp = self.client.post(
            "/orders/settings/api/accounting/disconnect/",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        self.config.refresh_from_db()
        self.assertFalse(self.config.is_active)
        self.assertEqual(self.config.credentials, {})
        # Webhook-token gewist zodat een re-koppel een verse registratie krijgt.
        self.assertEqual(self.config.webhook_token, "")

    def test_disconnect_keeps_accounting_enabled(self) -> None:
        self.client.post(
            "/orders/settings/api/accounting/disconnect/",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.accounting_enabled)


class AccountingAutoBookInvoicesTests(MadeFlowTestCase):
    """Test de toggle 'facturen automatisch open boeken' endpoint."""

    URL = "/orders/settings/api/accounting/auto-book/"

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"access_token": "secret"},
        )

    def test_toggle_off_saves_false(self) -> None:
        resp = self.client.post(self.URL, {}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(json.loads(resp.content)["success"])
        self.config.refresh_from_db()
        self.assertFalse(self.config.auto_book_invoices)

    def test_toggle_on_saves_true(self) -> None:
        self.config.auto_book_invoices = False
        self.config.save(update_fields=["auto_book_invoices"])
        resp = self.client.post(
            self.URL, {"auto_book_invoices": "on"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        self.assertEqual(resp.status_code, 200)
        self.config.refresh_from_db()
        self.assertTrue(self.config.auto_book_invoices)

    def test_non_moneybird_provider_rejected(self) -> None:
        self.config.provider = "snelstart"
        self.config.save(update_fields=["provider"])
        resp = self.client.post(
            self.URL, {"auto_book_invoices": "on"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        self.assertEqual(resp.status_code, 400)
        self.config.refresh_from_db()
        # Niet aangeraakt (blijft de model-default True).
        self.assertTrue(self.config.auto_book_invoices)

    def test_no_config_returns_400(self) -> None:
        self.config.delete()
        resp = self.client.post(
            self.URL, {"auto_book_invoices": "on"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        self.assertEqual(resp.status_code, 400)

    @skipIf(_SNELSTART_WIP, _SNELSTART_WIP_REASON)
    def test_toggle_rendered_for_active_moneybird(self) -> None:
        resp = self.client.get("/settings/facturatie/")
        self.assertContains(resp, "Facturen automatisch boeken in Moneybird")

    def test_toggle_hidden_for_non_moneybird(self) -> None:
        self.config.provider = "snelstart"
        self.config.save(update_fields=["provider"])
        resp = self.client.get("/settings/facturatie/")
        self.assertNotContains(resp, "Facturen automatisch boeken in Moneybird")


class AccountingSnelStartConnectTests(MadeFlowTestCase):
    """Test SnelStart API key connection."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])

    @skipIf(_SNELSTART_WIP, _SNELSTART_WIP_REASON)
    def test_connect_creates_config(self) -> None:
        resp = self.client.post(
            "/orders/settings/api/accounting/snelstart-connect/",
            {"primary_key": "pk-123", "client_key": "ck-456"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertEqual(config.provider, "snelstart")
        self.assertTrue(config.is_active)
        self.assertEqual(get_secret(config.credentials, "primary_key"), "pk-123")

    def test_connect_requires_both_keys(self) -> None:
        resp = self.client.post(
            "/orders/settings/api/accounting/snelstart-connect/",
            {"primary_key": "pk-123"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = json.loads(resp.content)
        self.assertFalse(data["success"])


_LEDGER_MAPPING_URL = "/orders/settings/api/accounting/ledger-mapping/"


def _moneybird_credentials_with_mapping(mapping: dict[str, str]) -> dict[str, object]:
    """Moneybird-credentials met een grootboek-cache + bestaande mapping."""
    return {
        "access_token": "x",
        "administration_id": "1",
        "ledger_accounts": [
            {"id": "gb-brood", "account_id": "8001", "name": "Brood"},
            {"id": "gb-koek", "account_id": "8002", "name": "Koek"},
        ],
        "ledger_accounts_mapping": mapping,
    }


class AccountingSaveLedgerMappingTests(MadeFlowTestCase):
    """Mapping-opslag bewaart systeem-sleutels (1300/1600/kas) bij opslaan."""

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials=_moneybird_credentials_with_mapping(
                {
                    "8001": "gb-brood",
                    "1300": "sys-1300",
                    "1600": "sys-1600",
                    "kas": "sys-kas",
                }
            ),
        )
        ProductCategory.objects.create(tenant=self.tenant, name="Brood", ledger_category="8001")

    def _post(self, payload: dict[str, str]) -> Any:
        return self.client.post(
            _LEDGER_MAPPING_URL,
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

    def _mapping(self) -> dict[str, str]:
        self.config.refresh_from_db()
        return dict(self.config.credentials["ledger_accounts_mapping"])

    def test_save_preserves_system_keys(self) -> None:
        resp = self._post({"8001": "gb-koek"})
        self.assertEqual(resp.status_code, 200)
        mapping = self._mapping()
        self.assertEqual(mapping["8001"], "gb-koek")  # categorie geüpdatet
        self.assertEqual(mapping["1300"], "sys-1300")  # systeem-sleutels behouden
        self.assertEqual(mapping["1600"], "sys-1600")
        self.assertEqual(mapping["kas"], "sys-kas")

    def test_unknown_rubriek_rejected_and_nothing_saved(self) -> None:
        resp = self._post({"9999": "gb-koek"})
        self.assertEqual(resp.status_code, 400)
        mapping = self._mapping()
        self.assertEqual(mapping["8001"], "gb-brood")  # ongewijzigd
        self.assertEqual(mapping["kas"], "sys-kas")

    def test_invalid_grootboek_id_rejected(self) -> None:
        resp = self._post({"8001": "niet-bestaand-id"})
        self.assertEqual(resp.status_code, 400)
        mapping = self._mapping()
        self.assertEqual(mapping["8001"], "gb-brood")
        self.assertEqual(mapping["kas"], "sys-kas")


class AccountingSaveLedgerMappingIsolationTests(TwoTenantTestCase):
    """Opslaan door tenant A raakt de mapping van tenant B niet."""

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials=_moneybird_credentials_with_mapping(
                {"8001": "gb-brood", "1300": "sys-1300", "kas": "sys-kas"}
            ),
        )
        ProductCategory.objects.create(tenant=self.tenant, name="Brood", ledger_category="8001")
        self.other_config = AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="moneybird",
            is_active=True,
            credentials=_moneybird_credentials_with_mapping(
                {"1300": "other-1300", "kas": "other-kas"}
            ),
        )

    def test_save_does_not_touch_other_tenant_mapping(self) -> None:
        resp = self.client.post(
            _LEDGER_MAPPING_URL,
            data=json.dumps({"8001": "gb-koek"}),
            content_type="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        self.other_config.refresh_from_db()
        self.assertEqual(
            self.other_config.credentials["ledger_accounts_mapping"],
            {"1300": "other-1300", "kas": "other-kas"},
        )


_REFRESH_URL = "/orders/settings/api/accounting/refresh-ledger/"


def _moneybird_creds_for_refresh(
    cache: list[dict[str, str]], mapping: dict[str, str]
) -> dict[str, object]:
    """Moneybird-credentials met een vers token (geen refresh-HTTP in de fetch)."""
    return {
        "access_token": "test-token",
        "refresh_token": "test-refresh",
        "expires_at": 9999999999,
        "administration_id": "123456",
        "ledger_accounts": cache,
        "ledger_accounts_mapping": mapping,
    }


_OLD_CACHE = [{"id": "old-1", "account_id": "8000", "name": "Oude rekening"}]
_FULL_MAPPING = {"8000": "old-1", "1300": "mollie-id", "1600": "btw-id", "kas": "kas-id"}


class RefreshLedgerAccountsServiceTests(MadeFlowTestCase):
    """refresh_ledger_accounts ververst alleen de cache, nooit de mapping."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials=_moneybird_creds_for_refresh(list(_OLD_CACHE), dict(_FULL_MAPPING)),
        )

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_happy_updates_cache_and_returns_count(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(
            status_code=200,
            json=lambda: [
                {"id": "new-1", "account_id": "8000", "name": "Omzet"},
                {"id": "new-2", "account_id": "1300", "name": "Tussenrekening Mollie"},
            ],
        )
        count = refresh_ledger_accounts(self.config)

        self.assertEqual(count, 2)
        self.config.refresh_from_db()
        self.assertEqual(
            self.config.credentials["ledger_accounts"],
            [
                {"id": "new-1", "account_id": "8000", "name": "Omzet", "financial_account_id": ""},
                {
                    "id": "new-2",
                    "account_id": "1300",
                    "name": "Tussenrekening Mollie",
                    "financial_account_id": "",
                },
            ],
        )

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_mapping_untouched_byte_for_byte(self, mock_req: MagicMock) -> None:
        # Kerntest: 1300/1600/kas + categorie-koppeling blijven exact gelijk.
        mock_req.return_value = MagicMock(
            status_code=200,
            json=lambda: [{"id": "new-1", "account_id": "8000", "name": "Omzet"}],
        )
        refresh_ledger_accounts(self.config)

        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["ledger_accounts_mapping"], _FULL_MAPPING)

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_empty_guard_keeps_cache_and_raises(self, mock_req: MagicMock) -> None:
        # Lege respons -> bestaande cache blijft, fout, niets als leeg gepersisteerd.
        mock_req.return_value = MagicMock(status_code=200, json=lambda: [])
        with self.assertRaises(AccountingSyncError):
            refresh_ledger_accounts(self.config)

        self.assertEqual(self.config.credentials["ledger_accounts"], _OLD_CACHE)
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["ledger_accounts"], _OLD_CACHE)

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_provider_error_propagates_cache_and_mapping_intact(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(status_code=500, text="boom")
        with self.assertRaises(AccountingSyncError):
            refresh_ledger_accounts(self.config)

        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["ledger_accounts"], _OLD_CACHE)
        self.assertEqual(self.config.credentials["ledger_accounts_mapping"], _FULL_MAPPING)

    def test_unknown_provider_raises(self) -> None:
        self.config.provider = "geenpakket"
        with self.assertRaises(AccountingSyncError):
            refresh_ledger_accounts(self.config)


class RefreshLedgerAccountsIsolationTests(TwoTenantTestCase):
    """Verversen op tenant A raakt de config van tenant B niet."""

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_refresh_does_not_touch_other_tenant(self, mock_req: MagicMock) -> None:
        config_a = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials=_moneybird_creds_for_refresh(list(_OLD_CACHE), {"8000": "a-id"}),
        )
        b_cache = [{"id": "b-1", "account_id": "9000", "name": "B rekening"}]
        b_mapping = {"9000": "b-1", "1300": "b-1300"}
        config_b = AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="moneybird",
            is_active=True,
            credentials=_moneybird_creds_for_refresh(b_cache, b_mapping),
        )
        mock_req.return_value = MagicMock(
            status_code=200,
            json=lambda: [{"id": "new", "account_id": "8000", "name": "Omzet"}],
        )

        refresh_ledger_accounts(config_a)

        config_b.refresh_from_db()
        self.assertEqual(config_b.credentials["ledger_accounts"], b_cache)
        self.assertEqual(config_b.credentials["ledger_accounts_mapping"], b_mapping)


class AccountingRefreshLedgerEndpointTests(MadeFlowTestCase):
    """De POST-endpoint: OWNER-gate, inactief/ontbrekend, happy + empty."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials=_moneybird_creds_for_refresh(list(_OLD_CACHE), dict(_FULL_MAPPING)),
        )

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_happy_post_refreshes(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(
            status_code=200,
            json=lambda: [
                {"id": "n1", "account_id": "8000", "name": "Omzet"},
                {"id": "n2", "account_id": "1300", "name": "Mollie"},
            ],
        )
        resp = self.client.post(_REFRESH_URL, HTTP_X_REQUESTED_WITH="XMLHttpRequest")

        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertTrue(data["success"])
        self.assertEqual(data["count"], 2)

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_empty_returns_error_and_keeps_cache(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(status_code=200, json=lambda: [])
        resp = self.client.post(_REFRESH_URL, HTTP_X_REQUESTED_WITH="XMLHttpRequest")

        data = json.loads(resp.content)
        self.assertFalse(data["success"])
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["ledger_accounts"], _OLD_CACHE)
        self.assertEqual(self.config.credentials["ledger_accounts_mapping"], _FULL_MAPPING)

    def test_non_owner_403(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_BAKER
        )
        resp = self.client.post(_REFRESH_URL, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(resp.status_code, 403)
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["ledger_accounts"], _OLD_CACHE)

    def test_inactive_config_returns_error(self) -> None:
        self.config.is_active = False
        self.config.save(update_fields=["is_active"])
        resp = self.client.post(_REFRESH_URL, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertFalse(json.loads(resp.content)["success"])

    def test_no_config_returns_error(self) -> None:
        self.config.delete()
        resp = self.client.post(_REFRESH_URL, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertFalse(json.loads(resp.content)["success"])

    def test_button_and_script_render_on_boekhouding_tab(self) -> None:
        # Render-plumbing: de knop, de refresh-route en het static JS-bestand
        # verschijnen op de Boekhouding-tab bij een actieve koppeling met cache.
        resp = self.client.get("/settings/boekhouding/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Ververs grootboeklijst")
        self.assertContains(resp, "/orders/settings/api/accounting/refresh-ledger/")
        self.assertContains(resp, "settings-accounting.js")
