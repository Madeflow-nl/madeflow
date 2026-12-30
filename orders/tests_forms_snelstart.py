"""Tests for the SnelStart connect-flow forms + views (COMMIT_4)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.urls import reverse

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.forms import SnelStartConnectForm, SnelStartSelectAdminForm
from orders.forms_accounting_setup import SnelStartActivateForm
from orders.models import AccountingConfig


class SnelStartConnectFormTests(MadeFlowTestCase):
    """Form valideert de maatwerksleutel (scenario B: 1 veld)."""

    def test_valid(self) -> None:
        form = SnelStartConnectForm({"maatwerksleutel": "abc-123"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["maatwerksleutel"], "abc-123")

    def test_strips_whitespace(self) -> None:
        form = SnelStartConnectForm({"maatwerksleutel": "  abc-123  "}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["maatwerksleutel"], "abc-123")

    def test_missing_field_invalid(self) -> None:
        form = SnelStartConnectForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("maatwerksleutel", form.errors)

    def test_whitespace_only_invalid(self) -> None:
        form = SnelStartConnectForm({"maatwerksleutel": "   "}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("maatwerksleutel", form.errors)


class SnelStartSelectAdminFormTests(MadeFlowTestCase):
    """Form valideert de administratie-keuze."""

    def test_valid(self) -> None:
        form = SnelStartSelectAdminForm({"administration_id": "adm-1"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["administration_id"], "adm-1")

    def test_empty_invalid(self) -> None:
        form = SnelStartSelectAdminForm({"administration_id": "  "}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("administration_id", form.errors)


@override_settings(SNELSTART_PRIMARY_KEY="pk-platform")
class SnelStartConnectViewTests(MadeFlowTestCase):
    """Connect-view: scenario B, error_key-mapping, multi-admin-signal."""

    def _metadata(self, admins: list[dict[str, str]]) -> dict[str, object]:
        return {
            "administrations": admins,
            "tax_rates": [{"id": "btw-1", "btwPercentage": 21.0}],
            "ledger_accounts": [{"id": "gb-1"}],
        }

    @patch("orders.services.accounting_snelstart_setup.fetch_metadata")
    def test_single_admin_success(self, mock_fetch: MagicMock) -> None:
        mock_fetch.return_value = self._metadata([{"id": "adm-1", "naam": "Bakkerij A"}])
        resp = self.client.post(
            reverse("orders:accounting_snelstart_connect"), {"maatwerksleutel": "ck-x"}
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertFalse(data["needs_admin_choice"])
        self.assertEqual(data["admin_count"], 1)
        self.assertEqual(data["tax_rate_count"], 1)
        self.assertEqual(data["ledger_count"], 1)
        self.assertEqual(data["default_admin_name"], "Bakkerij A")

    @patch("orders.services.accounting_snelstart_setup.fetch_metadata")
    def test_zero_admins(self, mock_fetch: MagicMock) -> None:
        """0 administraties -> success, geen admin-keuze, lege default-naam."""
        mock_fetch.return_value = self._metadata([])
        resp = self.client.post(
            reverse("orders:accounting_snelstart_connect"), {"maatwerksleutel": "ck-x"}
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertFalse(data["needs_admin_choice"])
        self.assertEqual(data["admin_count"], 0)
        self.assertEqual(data["default_admin_name"], "")
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertNotIn("selected_admin_id", config.credentials)

    @patch("orders.services.accounting_snelstart_setup.fetch_metadata")
    def test_multi_admin_signals_choice(self, mock_fetch: MagicMock) -> None:
        mock_fetch.return_value = self._metadata(
            [{"id": "adm-1", "naam": "Bakkerij A"}, {"id": "adm-2", "naam": "Bakkerij B"}]
        )
        resp = self.client.post(
            reverse("orders:accounting_snelstart_connect"), {"maatwerksleutel": "ck-x"}
        )
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertTrue(data["needs_admin_choice"])
        self.assertEqual(len(data["administrations"]), 2)
        # Bij >1 wordt nog geen admin vastgelegd (dat doet select-admin).
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertNotIn("selected_admin_id", config.credentials)

    @patch("orders.services.accounting_snelstart_setup.fetch_metadata")
    def test_401_maps_to_invalid_key(self, mock_fetch: MagicMock) -> None:
        mock_fetch.side_effect = AccountingSyncError("bad key", status_code=401)
        resp = self.client.post(
            reverse("orders:accounting_snelstart_connect"), {"maatwerksleutel": "ck-x"}
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error_key"], "invalid_key")

    @patch("orders.services.accounting_snelstart_setup.fetch_metadata")
    def test_403_maps_to_no_api_access(self, mock_fetch: MagicMock) -> None:
        mock_fetch.side_effect = AccountingSyncError("no access", status_code=403)
        resp = self.client.post(
            reverse("orders:accounting_snelstart_connect"), {"maatwerksleutel": "ck-x"}
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error_key"], "no_api_access")

    @patch("orders.services.accounting_snelstart_setup.fetch_metadata")
    def test_5xx_maps_to_unavailable(self, mock_fetch: MagicMock) -> None:
        mock_fetch.side_effect = AccountingSyncError("boom", status_code=503)
        resp = self.client.post(
            reverse("orders:accounting_snelstart_connect"), {"maatwerksleutel": "ck-x"}
        )
        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["error_key"], "unavailable")

    def test_invalid_input_returns_400(self) -> None:
        resp = self.client.post(
            reverse("orders:accounting_snelstart_connect"), {"maatwerksleutel": "  "}
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error_key"], "invalid_input")

    @override_settings(SNELSTART_PRIMARY_KEY="")
    def test_no_platform_key_returns_not_available(self) -> None:
        resp = self.client.post(
            reverse("orders:accounting_snelstart_connect"), {"maatwerksleutel": "ck-x"}
        )
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()["error_key"], "not_available")


@override_settings(SNELSTART_PRIMARY_KEY="pk-platform")
class SnelStartSelectAdminViewTests(MadeFlowTestCase):
    """Select-admin-view: slaat gekozen administratie op, valideert tegen cache."""

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "administrations_cache": [
                    {"id": "adm-1", "naam": "Bakkerij A"},
                    {"id": "adm-2", "naam": "Bakkerij B"},
                ]
            },
        )

    def test_stores_selected_admin(self) -> None:
        resp = self.client.post(
            reverse("orders:accounting_snelstart_select_admin"), {"administration_id": "adm-2"}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["success"])
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["selected_admin_id"], "adm-2")

    def test_unknown_admin_rejected(self) -> None:
        resp = self.client.post(
            reverse("orders:accounting_snelstart_select_admin"), {"administration_id": "adm-evil"}
        )
        self.assertEqual(resp.status_code, 400)
        self.config.refresh_from_db()
        self.assertNotIn("selected_admin_id", self.config.credentials)


class SnelStartActivateFormTests(MadeFlowTestCase):
    def test_ticked_box_gives_akkoord(self) -> None:
        form = SnelStartActivateForm({"scopes_akkoord": "on"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["scopes_akkoord"])

    def test_missing_box_is_valid_but_no_akkoord(self) -> None:
        form = SnelStartActivateForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["scopes_akkoord"])
