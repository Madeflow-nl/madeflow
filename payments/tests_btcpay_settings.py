"""Tests voor de BTCPay-koppelkaart op de Betalingen-tab (COMMIT_3).

Card-zichtbaarheid (alleen met de feature gate ``bitcoin_enabled``), opslaan/
ontkoppelen via de tab-POST, het test-endpoint, activity-log en
tenant-isolatie. Patroon: tests_mollie_settings. De form-tests staan in
``tests_forms.py`` en de verificatie-helper-tests in
``tests_services_btcpay.py`` (test-coverage-gates).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import Client, override_settings
from django.urls import reverse

from core.models import ActivityLog, TenantStaff
from core.test_base import TwoTenantTestCase
from payments.models import TenantPaymentSettings

_TEST_URL = "/payments/settings/api/btcpay/test/"
_VERIFY = "payments.forms.verify_btcpay_credentials"
_VERIFY_VIEW = "payments.views_btcpay.verify_btcpay_credentials"

_VALID_DATA = {
    "btcpay_server_url": "https://btcpay.example.nl",
    "btcpay_store_id": "store123",
    "btcpay_api_key": "token_abc",
    "btcpay_webhook_secret": "whsec_xyz",
}


def _configure(settings_obj: TenantPaymentSettings) -> None:
    settings_obj.btcpay_server_url = _VALID_DATA["btcpay_server_url"]
    settings_obj.btcpay_store_id = _VALID_DATA["btcpay_store_id"]
    settings_obj.btcpay_api_key = _VALID_DATA["btcpay_api_key"]
    settings_obj.btcpay_webhook_secret = _VALID_DATA["btcpay_webhook_secret"]
    settings_obj.save()


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class BtcpayCardVisibilityTests(TwoTenantTestCase):
    """De card verschijnt alleen met de feature gate ``bitcoin_enabled``."""

    def _settings_url(self) -> str:
        return reverse("core:settings_tab", kwargs={"tab": "betalingen"})

    def test_card_hidden_without_feature_gate(self) -> None:
        resp = self.client.get(self._settings_url())
        self.assertNotContains(resp, "Bitcoin (BTCPay)")

    def test_card_shown_with_feature_gate(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        resp = self.client.get(self._settings_url())
        self.assertContains(resp, "Bitcoin (BTCPay)")
        self.assertContains(resp, "Niet gekoppeld")

    def test_configured_state_shows_test_and_disconnect(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        _configure(settings_obj)
        resp = self.client.get(self._settings_url())
        self.assertContains(resp, "Gekoppeld")
        self.assertContains(resp, "Test verbinding")
        self.assertContains(resp, "Ontkoppelen")

    def test_secrets_never_rendered_back(self) -> None:
        """API-key en webhook-secret verschijnen nooit in de pagina-bron."""
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        _configure(settings_obj)
        resp = self.client.get(self._settings_url())
        self.assertNotContains(resp, "token_abc")
        self.assertNotContains(resp, "whsec_xyz")


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class BtcpaySettingsPostTests(TwoTenantTestCase):
    """Opslaan/ontkoppelen via de tab-POST, met activity-log en tenant-isolatie."""

    def setUp(self) -> None:
        super().setUp()
        policy = patch("payments.forms.validate_outbound_url")
        policy.start()
        self.addCleanup(policy.stop)
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        self.url = reverse("core:settings_tab", kwargs={"tab": "betalingen"})

    def _post_save(self) -> object:
        return self.client.post(self.url, {"btcpay_form": "1", **_VALID_DATA})

    @patch(_VERIFY, return_value=True)
    def test_save_persists_and_logs_activity(self, mock_verify: MagicMock) -> None:
        self._post_save()
        settings_obj = TenantPaymentSettings.objects.get(tenant=self.tenant)
        self.assertTrue(settings_obj.btcpay_configured)
        self.assertEqual(settings_obj.btcpay_server_url, "https://btcpay.example.nl")
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="btcpay_connected").exists()
        )

    @patch(_VERIFY, return_value=False)
    def test_broken_key_saves_nothing(self, mock_verify: MagicMock) -> None:
        self._post_save()
        settings_obj = TenantPaymentSettings.objects.get(tenant=self.tenant)
        self.assertFalse(settings_obj.btcpay_configured)
        self.assertEqual(settings_obj.btcpay_server_url, "")
        self.assertFalse(
            ActivityLog.objects.filter(tenant=self.tenant, action="btcpay_connected").exists()
        )

    @patch(_VERIFY, return_value=True)
    def test_save_does_not_touch_other_tenant(self, mock_verify: MagicMock) -> None:
        self._post_save()
        other = TenantPaymentSettings.objects.get(tenant=self.other_tenant)
        self.assertFalse(other.btcpay_configured)
        self.assertEqual(other.btcpay_server_url, "")

    def test_disconnect_wipes_fields_and_logs(self) -> None:
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        _configure(settings_obj)
        self.client.post(self.url, {"btcpay_disconnect": "1"})
        settings_obj.refresh_from_db()
        self.assertFalse(settings_obj.btcpay_configured)
        self.assertEqual(settings_obj.btcpay_server_url, "")
        self.assertEqual(settings_obj.btcpay_api_key, "")
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="btcpay_disconnected").exists()
        )

    def test_disconnect_wipes_node_key_too(self) -> None:
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        _configure(settings_obj)
        settings_obj.btcpay_lightning_api_key = "node_key"
        settings_obj.save(update_fields=["btcpay_lightning_api_key"])

        self.client.post(self.url, {"btcpay_disconnect": "1"})

        settings_obj.refresh_from_db()
        # Zou de node-sleutel blijven staan, dan blijft er een sleutel achter die
        # betalingen kan versturen vanaf de node.
        self.assertEqual(settings_obj.btcpay_lightning_api_key, "")

    @patch(_VERIFY, return_value=True)
    def test_koppelen_raakt_de_node_sleutel_niet(self, mock_verify: MagicMock) -> None:
        """De node-sleutel staat los van de koppeling en gaat via zijn eigen form."""
        self._post_save()
        settings_obj = TenantPaymentSettings.objects.get(tenant=self.tenant)
        self.assertTrue(settings_obj.btcpay_configured)
        self.assertEqual(settings_obj.btcpay_lightning_api_key, "")

    def test_post_without_login_denied(self) -> None:
        anon = Client()
        resp = anon.post(self.url, {"btcpay_form": "1", **_VALID_DATA})
        self.assertIn(resp.status_code, (302, 403))
        settings_obj = TenantPaymentSettings.objects.get(tenant=self.tenant)
        self.assertFalse(settings_obj.btcpay_configured)


class BtcpayNodeKeyPostTests(TwoTenantTestCase):
    """De losse node-sleutel op een BESTAANDE koppeling.

    Het koppelformulier verschijnt alleen zolang er geen koppeling is; wie al
    gekoppeld was kon de sleutel dus niet kwijt zonder te ontkoppelen. Dit form
    lost dat op zonder de vier koppelvelden te raken.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        self.url = reverse("core:settings_tab", kwargs={"tab": "betalingen"})
        self.settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        _configure(self.settings_obj)

    def _post_key(self, value: str) -> object:
        return self.client.post(
            self.url, {"btcpay_node_key_form": "1", "btcpay_lightning_api_key": value}
        )

    def test_sleutel_opslaan_raakt_de_koppeling_niet(self) -> None:
        self._post_key("node_key")

        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.btcpay_lightning_api_key, "node_key")
        # De vier koppelvelden staan er nog: dit was precies het gat.
        self.assertTrue(self.settings_obj.btcpay_configured)
        self.assertEqual(self.settings_obj.btcpay_server_url, "https://btcpay.example.nl")

    def test_sleutel_vervangen(self) -> None:
        self._post_key("oude_sleutel")
        self._post_key("nieuwe_sleutel")

        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.btcpay_lightning_api_key, "nieuwe_sleutel")

    def test_leeg_opslaan_trekt_de_sleutel_in(self) -> None:
        self._post_key("node_key")

        self._post_key("")

        self.settings_obj.refresh_from_db()
        # Intrekken zonder ontwikkelaar: deze sleutel mag meer dan de koppelsleutel.
        self.assertEqual(self.settings_obj.btcpay_lightning_api_key, "")
        self.assertTrue(self.settings_obj.btcpay_configured)

    def test_opslaan_wordt_gelogd(self) -> None:
        self._post_key("node_key")

        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="btcpay_node_key_set").exists()
        )

    def test_intrekken_wordt_apart_gelogd(self) -> None:
        self._post_key("node_key")
        self._post_key("")

        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="btcpay_node_key_cleared"
            ).exists()
        )

    def test_andere_tenant_blijft_ongemoeid(self) -> None:
        self._post_key("node_key")

        other = TenantPaymentSettings.objects.get(tenant=self.other_tenant)
        self.assertEqual(other.btcpay_lightning_api_key, "")


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class BtcpayTestEndpointTests(TwoTenantTestCase):
    """Owner-only test-endpoint (patroon mollie_test)."""

    def _make_employee_client(self) -> Client:
        emp = get_user_model().objects.create_user(username="emp", password="x")  # noqa: S106
        TenantStaff.objects.create(user=emp, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE)
        client = Client()
        client.login(username="emp", password="x")  # noqa: S106
        return client

    @patch(_VERIFY_VIEW, return_value=True)
    def test_configured_and_working_returns_success(self, mock_verify: MagicMock) -> None:
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        _configure(settings_obj)
        resp = self.client.post(_TEST_URL)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["success"])

    @patch(_VERIFY_VIEW, return_value=False)
    def test_configured_but_broken_returns_error(self, mock_verify: MagicMock) -> None:
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        _configure(settings_obj)
        resp = self.client.post(_TEST_URL)
        self.assertFalse(resp.json()["success"])

    def test_unconfigured_returns_error_without_network(self) -> None:
        resp = self.client.post(_TEST_URL)
        self.assertFalse(resp.json()["success"])

    @patch("payments.btcpay_transport._send_once")
    def test_private_stored_server_returns_error_without_http(self, send: MagicMock) -> None:
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        _configure(settings_obj)
        settings_obj.btcpay_server_url = "https://127.0.0.1"
        settings_obj.save(update_fields=["btcpay_server_url"])

        resp = self.client.post(_TEST_URL)

        self.assertFalse(resp.json()["success"])
        send.assert_not_called()

    def test_non_owner_forbidden(self) -> None:
        emp_client = self._make_employee_client()
        self.assertEqual(emp_client.post(_TEST_URL).status_code, 403)
