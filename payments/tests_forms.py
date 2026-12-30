"""Dedicated form tests voor payments forms."""

from __future__ import annotations

import socket
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TestCase

from core.services.oauth_state import store_oauth_state
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from payments.forms import (
    BtcpayNodeKeyForm,
    BtcpaySettingsForm,
    KlantgroepBetaalwijzesForm,
    MollieKeyForm,
    MollieOAuthCallbackForm,
    MollieWebhookForm,
    PayoutListForm,
    TenantPaymentSettingsForm,
)


class MollieOAuthCallbackFormTests(MadeFlowTestCase):
    """Fail-closed validatie van de Mollie OAuth-callback-form."""

    def test_valid_code_and_state_resolves_tenant(self) -> None:
        nonce = store_oauth_state(self.tenant.pk, "mollie")
        form = MollieOAuthCallbackForm({"code": "c", "state": nonce})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["tenant"], self.tenant)

    def test_error_without_code_is_valid(self) -> None:
        nonce = store_oauth_state(self.tenant.pk, "mollie")
        form = MollieOAuthCallbackForm({"error": "access_denied", "state": nonce})
        self.assertTrue(form.is_valid(), form.errors)

    def test_neither_code_nor_error_invalid(self) -> None:
        nonce = store_oauth_state(self.tenant.pk, "mollie")
        form = MollieOAuthCallbackForm({"state": nonce})
        self.assertFalse(form.is_valid())

    def test_bad_state_invalid(self) -> None:
        form = MollieOAuthCallbackForm({"code": "c", "state": "niet-bestaand"})
        self.assertFalse(form.is_valid())

    def test_wrong_provider_invalid(self) -> None:
        nonce = store_oauth_state(self.tenant.pk, "moneybird")
        form = MollieOAuthCallbackForm({"code": "c", "state": nonce})
        self.assertFalse(form.is_valid())


class MollieWebhookFormTest(TestCase):
    """Tests voor MollieWebhookForm."""

    def test_valid(self) -> None:
        data = {"id": "tr_12345"}
        form = MollieWebhookForm(data)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["id"], "tr_12345")

    def test_invalid_missing_id(self) -> None:
        form = MollieWebhookForm({})
        self.assertFalse(form.is_valid())
        self.assertIn("id", form.errors)

    def test_invalid_empty_id(self) -> None:
        form = MollieWebhookForm({"id": ""})
        self.assertFalse(form.is_valid())


class TenantPaymentSettingsFormTest(MadeFlowTestCase):
    """Tests voor TenantPaymentSettingsForm (COMMIT_12)."""

    def test_valid_decimal_with_comma(self) -> None:
        """Accepteert NL-komma via DutchDecimalField."""
        form = TenantPaymentSettingsForm(
            data={"min_online_payment_amount": "10,00"}, tenant=self.tenant
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["min_online_payment_amount"], Decimal("10.00"))

    def test_invalid_negative_amount(self) -> None:
        """Negatief bedrag wordt geweigerd door MinValueValidator."""
        form = TenantPaymentSettingsForm(
            data={"min_online_payment_amount": "-3.00"}, tenant=self.tenant
        )
        self.assertFalse(form.is_valid())
        self.assertIn("min_online_payment_amount", form.errors)


class PayoutListFormTest(TestCase):
    """Tests voor het GET-Form van de Uitbetalingen-lijst (paginering)."""

    def test_valid_page(self) -> None:
        self.assertEqual(PayoutListForm({"page": "3"}).page_number, 3)

    def test_missing_page_defaults_to_one(self) -> None:
        self.assertEqual(PayoutListForm({}).page_number, 1)

    def test_invalid_page_defaults_to_one(self) -> None:
        for value in ["abc", "0", "-2"]:
            self.assertEqual(PayoutListForm({"page": value}).page_number, 1)


class BtcpaySettingsFormTests(MadeFlowTestCase):
    """BTCPay-koppelform: alles-of-niets + live key-verificatie (COMMIT_3).

    Halve config = veldfout (fail-closed); een kapotte key wordt NOOIT
    opgeslagen (patroon ``verify_mollie_api_key``). Verificatie gemockt.
    """

    VALID_DATA = {
        "btcpay_server_url": "https://btcpay.example.nl",
        "btcpay_store_id": "store123",
        "btcpay_api_key": "token_abc",
        "btcpay_webhook_secret": "whsec_xyz",
    }

    def setUp(self) -> None:
        super().setUp()
        policy = patch("payments.forms.validate_outbound_url")
        policy.start()
        self.addCleanup(policy.stop)

    def test_empty_form_invalid_all_fields_required(self) -> None:
        form = BtcpaySettingsForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        for field in self.VALID_DATA:
            self.assertIn(field, form.errors)

    def test_partial_config_invalid(self) -> None:
        data = dict(self.VALID_DATA)
        data.pop("btcpay_webhook_secret")
        form = BtcpaySettingsForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("btcpay_webhook_secret", form.errors)

    @patch("payments.forms.verify_btcpay_credentials", return_value=True)
    def test_valid_form_with_working_key(self, mock_verify: MagicMock) -> None:
        form = BtcpaySettingsForm(dict(self.VALID_DATA), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        mock_verify.assert_called_once_with("https://btcpay.example.nl", "store123", "token_abc")

    @patch("payments.forms.verify_btcpay_credentials", return_value=False)
    def test_broken_key_rejected_fail_closed(self, mock_verify: MagicMock) -> None:
        form = BtcpaySettingsForm(dict(self.VALID_DATA), tenant=self.tenant)
        self.assertFalse(form.is_valid())


class BtcpaySettingsSecurityFormTests(MadeFlowTestCase):
    """Publiek HTTPS-doel en padveilige store-ID zijn harde veldgrenzen."""

    VALID_DATA = BtcpaySettingsFormTests.VALID_DATA

    def test_private_server_is_rejected_before_credential_check(self) -> None:
        data = {**self.VALID_DATA, "btcpay_server_url": "https://127.0.0.1"}
        with patch("payments.forms.verify_btcpay_credentials") as verify:
            form = BtcpaySettingsForm(data, tenant=self.tenant)
            self.assertFalse(form.is_valid())
        self.assertIn("btcpay_server_url", form.errors)
        verify.assert_not_called()

    @patch("payments.outbound_url.socket.getaddrinfo")
    def test_mixed_public_private_dns_is_rejected(self, resolve: MagicMock) -> None:
        resolve.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
        ]
        form = BtcpaySettingsForm(dict(self.VALID_DATA), tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("btcpay_server_url", form.errors)

    def test_store_id_with_path_traversal_is_rejected(self) -> None:
        data = {**self.VALID_DATA, "btcpay_store_id": "../admin"}
        with patch("payments.forms.validate_outbound_url"):
            form = BtcpaySettingsForm(data, tenant=self.tenant)
            self.assertFalse(form.is_valid())
        self.assertIn("btcpay_store_id", form.errors)

    @patch("payments.forms.verify_btcpay_credentials", return_value=True)
    @patch("payments.outbound_url.socket.getaddrinfo")
    def test_public_server_and_safe_store_are_accepted(
        self, resolve: MagicMock, verify: MagicMock
    ) -> None:
        resolve.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        form = BtcpaySettingsForm(dict(self.VALID_DATA), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        verify.assert_called_once()


class BtcpayNodeKeyFormTests(MadeFlowTestCase):
    """De losse node-sleutel: optioneel, en leeg is een geldige waarde.

    Leeg betekent intrekken (de meting stopt). Dat mag geen veldfout worden,
    anders kan een bakker de sleutel niet meer kwijt zonder ontwikkelaar.
    """

    def test_sleutel_invullen_is_geldig(self) -> None:
        form = BtcpayNodeKeyForm({"btcpay_lightning_api_key": "node_key"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["btcpay_lightning_api_key"], "node_key")

    def test_leeg_is_geldig_en_betekent_intrekken(self) -> None:
        form = BtcpayNodeKeyForm({"btcpay_lightning_api_key": ""}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["btcpay_lightning_api_key"], "")

    def test_veld_helemaal_weglaten_is_geldig(self) -> None:
        form = BtcpayNodeKeyForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_te_lange_sleutel_geweigerd(self) -> None:
        form = BtcpayNodeKeyForm({"btcpay_lightning_api_key": "x" * 201}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("btcpay_lightning_api_key", form.errors)


class MollieKeyFormTests(SimpleTestCase):
    """Buitendeur voor de Mollie checkout-key: alleen de live_/test_-vorm is geldig."""

    def test_live_key_passes(self) -> None:
        form = MollieKeyForm({"mollie_api_key": "live_aBcD1234567890aBcD1234567890xy"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["mollie_api_key"], "live_aBcD1234567890aBcD1234567890xy")

    def test_test_key_passes(self) -> None:
        form = MollieKeyForm({"mollie_api_key": "test_aBcD1234567890aBcD1234567890xy"})
        self.assertTrue(form.is_valid())

    def test_garbage_is_rejected(self) -> None:
        form = MollieKeyForm({"mollie_api_key": "niet-een-key"})
        self.assertFalse(form.is_valid())
        self.assertIn("mollie_api_key", form.errors)

    def test_wrong_prefix_is_rejected(self) -> None:
        form = MollieKeyForm({"mollie_api_key": "prod_aBcD1234567890aBcD1234567890xy"})
        self.assertFalse(form.is_valid())

    def test_too_short_is_rejected(self) -> None:
        form = MollieKeyForm({"mollie_api_key": "live_abc"})
        self.assertFalse(form.is_valid())


class KlantgroepBetaalwijzesFormTests(TwoTenantTestCase):
    """Vinkjes per klantgroep; alleen groepen van de eigen bakkerij (COMMIT_16b)."""

    def test_keuzes_per_eigen_groep(self) -> None:
        from products.models import PriceCategory

        cat = PriceCategory.objects.for_tenant(self.tenant).first()
        assert cat is not None
        form = KlantgroepBetaalwijzesForm(
            {f"payment_cod_{cat.pk}": "on", f"payment_cod_{self.other_price_category.pk}": "on"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        keuzes = form.keuzes()
        self.assertEqual(keuzes[cat.pk], {"cod"})
        self.assertNotIn(self.other_price_category.pk, keuzes)
