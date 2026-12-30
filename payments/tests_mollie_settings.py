"""Tests voor de Mollie-koppel-card op de Betaling-tab + de test/ontkoppel-API.

Card-zichtbaarheid (alleen bij eigen Mollie-betaal-key, besluit 1a), de
koppel-status in de context, en de owner-only settings-API (test = mini-call,
disconnect = creds wissen). `TwoTenantTestCase`, Mollie gemockt.
Zie docs/features/mollie-connect.md.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import Client, override_settings
from django.urls import reverse

from core.models import TenantStaff
from core.services.encrypted_credentials import get_secret, set_secret
from core.test_base import TwoTenantTestCase
from payments.models import TenantPaymentSettings

_TEST_URL = "/payments/settings/api/mollie/test/"
_DISCONNECT_URL = "/payments/settings/api/mollie/disconnect/"
_GET_CLIENT = "payments.views_mollie_oauth.get_valid_mollie_client"


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class MollieCardVisibilityTests(TwoTenantTestCase):
    """De card verschijnt alleen bij een eigen Mollie-betaal-key (besluit 1a)."""

    def _settings_url(self) -> str:
        return reverse("core:settings_tab", kwargs={"tab": "betalingen"})

    def test_card_hidden_without_own_mollie_key(self) -> None:
        # Default: geen eigen key -> geen card (geen koppel-pad).
        resp = self.client.get(self._settings_url())
        self.assertNotContains(resp, "Mollie-uitbetalingen")

    def test_card_shown_with_own_mollie_key(self) -> None:
        self.tenant.mollie_api_key = "test_key_xyz"
        self.tenant.save(update_fields=["mollie_api_key"])
        resp = self.client.get(self._settings_url())
        self.assertContains(resp, "Mollie-uitbetalingen")
        self.assertContains(resp, "Verbind met Mollie")  # niet-gekoppeld-state

    def test_connected_state_shows_test_and_disconnect(self) -> None:
        self.tenant.mollie_api_key = "test_key_xyz"
        self.tenant.save(update_fields=["mollie_api_key"])
        ps = TenantPaymentSettings.objects.get(tenant=self.tenant)
        set_secret(ps.mollie_oauth_credentials, "access_token", "acc")
        ps.mollie_oauth_status = TenantPaymentSettings.MOLLIE_OAUTH_STATUS_CONNECTED
        ps.save(update_fields=["mollie_oauth_credentials", "mollie_oauth_status"])

        resp = self.client.get(self._settings_url())
        self.assertContains(resp, "Gekoppeld")
        self.assertContains(resp, "Test verbinding")
        self.assertContains(resp, "Ontkoppelen")

    def test_error_state_shows_reason(self) -> None:
        self.tenant.mollie_api_key = "test_key_xyz"
        self.tenant.save(update_fields=["mollie_api_key"])
        ps = TenantPaymentSettings.objects.get(tenant=self.tenant)
        ps.mollie_oauth_status = TenantPaymentSettings.MOLLIE_OAUTH_STATUS_ERROR
        ps.mollie_oauth_last_error = "Koppeling verlopen - verbind opnieuw."
        ps.save(update_fields=["mollie_oauth_status", "mollie_oauth_last_error"])

        resp = self.client.get(self._settings_url())
        self.assertContains(resp, "Fout")
        self.assertContains(resp, "Koppeling verlopen")


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class MollieSettingsApiTests(TwoTenantTestCase):
    """Owner-only test/ontkoppel-endpoints (Mollie gemockt)."""

    def _make_employee_client(self) -> Client:
        emp = get_user_model().objects.create_user(username="emp", password="x")  # noqa: S106
        TenantStaff.objects.create(user=emp, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE)
        client = Client()
        client.login(username="emp", password="x")  # noqa: S106
        return client

    @patch(_GET_CLIENT)
    def test_test_connection_calls_mini_call_and_returns_ok(
        self, mock_get_client: MagicMock
    ) -> None:
        client = MagicMock()
        mock_get_client.return_value = client
        resp = self.client.post(_TEST_URL)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["success"])
        client.settlements.list.assert_called_once_with(limit=1)

    @patch(_GET_CLIENT)
    def test_test_connection_failure_sets_error_status(self, mock_get_client: MagicMock) -> None:
        client = MagicMock()
        client.settlements.list.side_effect = Exception("401")
        mock_get_client.return_value = client
        resp = self.client.post(_TEST_URL)
        self.assertFalse(resp.json()["success"])
        ps = TenantPaymentSettings.objects.get(tenant=self.tenant)
        self.assertEqual(ps.mollie_oauth_status, TenantPaymentSettings.MOLLIE_OAUTH_STATUS_ERROR)

    def test_test_connection_non_owner_forbidden(self) -> None:
        emp_client = self._make_employee_client()
        self.assertEqual(emp_client.post(_TEST_URL).status_code, 403)

    def test_disconnect_wipes_creds(self) -> None:
        ps = TenantPaymentSettings.objects.get(tenant=self.tenant)
        set_secret(ps.mollie_oauth_credentials, "access_token", "acc")
        ps.mollie_oauth_status = TenantPaymentSettings.MOLLIE_OAUTH_STATUS_CONNECTED
        ps.save(update_fields=["mollie_oauth_credentials", "mollie_oauth_status"])

        resp = self.client.post(_DISCONNECT_URL)
        self.assertEqual(resp.status_code, 200)
        ps.refresh_from_db()
        self.assertEqual(ps.mollie_oauth_credentials, {})
        self.assertEqual(ps.mollie_oauth_status, TenantPaymentSettings.MOLLIE_OAUTH_STATUS_NONE)

    def test_disconnect_non_owner_forbidden(self) -> None:
        emp_client = self._make_employee_client()
        self.assertEqual(emp_client.post(_DISCONNECT_URL).status_code, 403)

    def test_disconnect_tenant_a_does_not_touch_tenant_b(self) -> None:
        # Tenant B koppeling staat; A ontkoppelt -> B blijft ongemoeid.
        ps_b = TenantPaymentSettings.objects.get(tenant=self.other_tenant)
        set_secret(ps_b.mollie_oauth_credentials, "access_token", "acc_B")
        ps_b.mollie_oauth_status = TenantPaymentSettings.MOLLIE_OAUTH_STATUS_CONNECTED
        ps_b.save(update_fields=["mollie_oauth_credentials", "mollie_oauth_status"])

        self.client.post(_DISCONNECT_URL)  # acteert op self.tenant (A)

        ps_b.refresh_from_db()
        self.assertEqual(get_secret(ps_b.mollie_oauth_credentials, "access_token"), "acc_B")
        self.assertEqual(
            ps_b.mollie_oauth_status, TenantPaymentSettings.MOLLIE_OAUTH_STATUS_CONNECTED
        )
