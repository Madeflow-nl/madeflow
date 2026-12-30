"""Tests for Moneybird provider — mocked API responses."""

from __future__ import annotations

from typing import Any, cast
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.test import Client, override_settings

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase, vereist_app
from core.test_oauth import oauth_callback_and_finish
from orders.models import AccountingConfig
from orders.services.accounting_credentials import get_secret
from orders.services.providers.moneybird import (
    fetch_ledger_accounts,
    push_contact,
    push_credit_note,
    push_invoice,
    test_connection,
)
from orders.tests_provider_fixtures import make_recipient_snapshot


class MoneybirdTestBase(MadeFlowTestCase):
    """Base with configured AccountingConfig for Moneybird."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test-token",
                "refresh_token": "test-refresh",
                "expires_at": 9999999999,
                "administration_id": "123456",
                "tax_rates": {"9.0": "tr-9", "21.0": "tr-21"},
            },
        )
        self.export_dict = {
            "invoice_number": "MF-2026-0001",
            "invoice_date": "2026-03-31",
            "due_date": "2026-04-14",
            "currency": "EUR",
            "recipient": dict(
                make_recipient_snapshot(person="Test Klant", email="test@example.com")
            ),
            "line_items": [
                {
                    "product_name": "Croissant",
                    "quantity": 3,
                    "unit_price_excl_vat": "2.00",
                    "tax_rate": "9.0",
                },
            ],
        }


class PushInvoiceTests(MoneybirdTestBase):
    """Test push_invoice() API calls."""

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_sends_correct_data(self, mock_req: MagicMock) -> None:
        # First call: find contact (GET) -> not found
        # Second call: create contact (POST) -> created
        # Third call: create invoice (POST) -> created
        contact_resp = MagicMock(status_code=200)
        contact_resp.json.return_value = []

        create_contact_resp = MagicMock(status_code=201)
        create_contact_resp.json.return_value = {"id": "contact-1"}

        invoice_resp = MagicMock(status_code=201)
        invoice_resp.json.return_value = {"id": "inv-123"}

        mock_req.side_effect = [contact_resp, create_contact_resp, invoice_resp]

        ext_id = push_invoice(self.config, self.export_dict)

        self.assertEqual(ext_id, "inv-123")
        # Verify invoice creation call
        invoice_call = mock_req.call_args_list[2]
        payload = invoice_call.kwargs.get("json_data") or invoice_call[0][3]
        self.assertEqual(payload["sales_invoice"]["reference"], "MF-2026-0001")

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_reference_for_idempotency(self, mock_req: MagicMock) -> None:
        """Invoice number is sent as reference for idempotency."""
        mock_req.side_effect = [
            MagicMock(
                status_code=200,
                json=lambda: [
                    {
                        "id": "c1",
                        "email": "test@example.com",
                        "send_invoices_to_email": "test@example.com",
                    }
                ],
            ),
            MagicMock(status_code=201, json=lambda: {"id": "inv-456"}),
        ]
        ext_id = push_invoice(self.config, self.export_dict)
        self.assertEqual(ext_id, "inv-456")


class PushContactTests(MoneybirdTestBase):
    """Test push_contact() create-or-update."""

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_finds_existing_contact(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(
            status_code=200,
            json=lambda: [
                {
                    "id": "existing-1",
                    "email": "test@example.com",
                    "send_invoices_to_email": "test@example.com",
                }
            ],
        )
        snapshot = make_recipient_snapshot(email="test@example.com", person="Test")
        result = push_contact(self.config, cast(dict[str, Any], snapshot))
        self.assertEqual(result, "existing-1")

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_finds_contact_by_send_invoices_to_email(self, mock_req: MagicMock) -> None:
        """Regressie: push_contact vult alleen send_invoices_to_email; dat contact moet
        bij de volgende factuur gevonden worden, anders ontstaat elke keer een duplicaat."""
        mock_req.return_value = MagicMock(
            status_code=200,
            json=lambda: [
                {"id": "mf-1", "email": "", "send_invoices_to_email": "Lotus@Example.com"}
            ],
        )
        snapshot = make_recipient_snapshot(email="lotus@example.com", person="Lotus")
        result = push_contact(self.config, cast(dict[str, Any], snapshot))
        self.assertEqual(result, "mf-1")
        self.assertEqual(mock_req.call_count, 1)

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_query_hit_with_other_email_creates_new(self, mock_req: MagicMock) -> None:
        """De zoekquery is breed; alleen een exacte e-mailmatch telt."""
        search_resp = MagicMock(
            status_code=200,
            json=lambda: [
                {
                    "id": "x",
                    "email": "info@lotus.example",
                    "send_invoices_to_email": "info@lotus.example",
                }
            ],
        )
        create_resp = MagicMock(status_code=201, json=lambda: {"id": "new-2"})
        mock_req.side_effect = [search_resp, create_resp]
        snapshot = make_recipient_snapshot(email="lotus@example.com", person="Lotus")
        result = push_contact(self.config, cast(dict[str, Any], snapshot))
        self.assertEqual(result, "new-2")

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_creates_new_contact(self, mock_req: MagicMock) -> None:
        search_resp = MagicMock(status_code=200, json=lambda: [])
        create_resp = MagicMock(status_code=201, json=lambda: {"id": "new-1"})
        mock_req.side_effect = [search_resp, create_resp]
        snapshot = make_recipient_snapshot(email="new@example.com", person="New")
        result = push_contact(self.config, cast(dict[str, Any], snapshot))
        self.assertEqual(result, "new-1")

    def test_raises_without_email_and_name(self) -> None:
        snapshot = make_recipient_snapshot(email="", person="")
        with self.assertRaises(AccountingSyncError):
            push_contact(self.config, cast(dict[str, Any], snapshot))

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_without_email_finds_contact_by_name(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(
            status_code=200,
            json=lambda: [
                {"id": "km-1", "firstname": "Kees", "lastname": "Molenaar", "company_name": ""},
                {
                    "id": "x",
                    "firstname": "Kees",
                    "lastname": "Molenaar",
                    "company_name": "Molenaar BV",
                },
            ],
        )
        snapshot = make_recipient_snapshot(email="", person="Kees Molenaar")
        result = push_contact(self.config, cast(dict[str, Any], snapshot))
        self.assertEqual(result, "km-1")
        self.assertEqual(mock_req.call_count, 1)

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_without_email_creates_contact_without_email(self, mock_req: MagicMock) -> None:
        search_resp = MagicMock(status_code=200, json=lambda: [])
        create_resp = MagicMock(status_code=201, json=lambda: {"id": "new-3"})
        mock_req.side_effect = [search_resp, create_resp]
        snapshot = make_recipient_snapshot(email="", person="Kees Molenaar")
        result = push_contact(self.config, cast(dict[str, Any], snapshot))
        self.assertEqual(result, "new-3")
        payload = mock_req.call_args_list[1].args[3]["contact"]
        self.assertEqual((payload["firstname"], payload["lastname"]), ("Kees", "Molenaar"))
        self.assertEqual(payload["send_invoices_to_email"], "")

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_without_email_same_name_twice_creates_new(self, mock_req: MagicMock) -> None:
        """Twee gelijknamige contacten: niet gokken, nieuw contact."""
        dubbel = [
            {"id": "a", "firstname": "Jan", "lastname": "Bakker", "company_name": ""},
            {"id": "b", "firstname": "Jan", "lastname": "Bakker", "company_name": ""},
        ]
        search_resp = MagicMock(status_code=200, json=lambda: dubbel)
        create_resp = MagicMock(status_code=201, json=lambda: {"id": "new-4"})
        mock_req.side_effect = [search_resp, create_resp]
        snapshot = make_recipient_snapshot(email="", person="Jan Bakker")
        result = push_contact(self.config, cast(dict[str, Any], snapshot))
        self.assertEqual(result, "new-4")

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_push_contact_handles_real_snapshot_format(self, mock_req: MagicMock) -> None:
        """Rode test: bewijst dat push_contact de echte snapshot-keys niet leest.

        De huidige provider leest 'company_name'/'name'/'address'/'postcode'/'city',
        maar de echte snapshot heeft 'company'/'person'/'address_lines'. COMMIT_2 fixt dit.
        """
        search_resp = MagicMock(status_code=200, json=lambda: [])
        create_resp = MagicMock(status_code=201, json=lambda: {"id": "new-1"})
        mock_req.side_effect = [search_resp, create_resp]

        snapshot = make_recipient_snapshot(company="Herberg De Wilg")
        push_contact(self.config, cast(dict[str, Any], snapshot))

        create_call = mock_req.call_args_list[1]
        payload = create_call.kwargs.get("json_data") or create_call[0][3]
        self.assertEqual(payload["contact"]["company_name"], "Herberg De Wilg")


class PushCreditNoteTests(MoneybirdTestBase):
    """Test push_credit_note()."""

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_links_to_original(self, mock_req: MagicMock) -> None:
        mock_req.side_effect = [
            MagicMock(
                status_code=200,
                json=lambda: [
                    {
                        "id": "c1",
                        "email": "test@example.com",
                        "send_invoices_to_email": "test@example.com",
                    }
                ],
            ),
            MagicMock(status_code=201, json=lambda: {"id": "cn-1"}),
        ]
        ext_id = push_credit_note(self.config, self.export_dict, "orig-inv-123")
        self.assertEqual(ext_id, "cn-1")
        # Verify original_sales_invoice_id in payload
        create_call = mock_req.call_args_list[1]
        payload = create_call.kwargs.get("json_data") or create_call[0][3]
        self.assertEqual(payload["sales_invoice"]["original_sales_invoice_id"], "orig-inv-123")

    def test_graceful_fail_no_original(self) -> None:
        with self.assertRaises(AccountingSyncError) as ctx:
            push_credit_note(self.config, self.export_dict, "")
        self.assertIn("niet gesyncet", str(ctx.exception))


class RateLimitTests(MoneybirdTestBase):
    """Test 429 rate limit handling."""

    @patch("orders.services.providers.moneybird.requests.request")
    def test_retry_on_429_then_success(self, mock_request: MagicMock) -> None:
        from orders.services.providers.moneybird import _request_with_retry

        resp_429 = MagicMock(status_code=429, headers={"Retry-After": "1"})
        resp_200 = MagicMock(status_code=200)
        mock_request.side_effect = [resp_429, resp_200]

        result = _request_with_retry("GET", "http://test", {})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(mock_request.call_count, 2)

    @patch("orders.services.providers.moneybird.requests.request")
    def test_fail_on_double_429(self, mock_request: MagicMock) -> None:
        from orders.services.providers.moneybird import _request_with_retry

        resp_429 = MagicMock(status_code=429, headers={"Retry-After": "1"})
        mock_request.return_value = resp_429

        with self.assertRaises(AccountingSyncError):
            _request_with_retry("GET", "http://test", {})


class ReadAfterWrite404Tests(MoneybirdTestBase):
    """Test opt-in 404-herkansing (read-after-write bij Moneybird)."""

    @patch("orders.services.providers.moneybird.time.sleep")
    @patch("orders.services.providers.moneybird.requests.request")
    def test_retry_on_404_then_success(
        self, mock_request: MagicMock, mock_sleep: MagicMock
    ) -> None:
        from orders.services.providers.moneybird import _request_with_retry

        resp_404 = MagicMock(status_code=404, text="record not found")
        resp_200 = MagicMock(status_code=200)
        mock_request.side_effect = [resp_404, resp_200]

        result = _request_with_retry("GET", "http://test", {}, retry_on_404=True)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(mock_request.call_count, 2)

    @patch("orders.services.providers.moneybird.time.sleep")
    @patch("orders.services.providers.moneybird.requests.request")
    def test_no_404_retry_when_not_opted_in(
        self, mock_request: MagicMock, mock_sleep: MagicMock
    ) -> None:
        """Zonder opt-in blijft een 404 een 404 (drift-teruglees rekent daarop)."""
        from orders.services.providers.moneybird import _request_with_retry

        mock_request.return_value = MagicMock(status_code=404, text="record not found")

        result = _request_with_retry("GET", "http://test", {})
        self.assertEqual(result.status_code, 404)
        self.assertEqual(mock_request.call_count, 1)
        mock_sleep.assert_not_called()

    @patch("orders.services.providers.moneybird.time.sleep")
    @patch("orders.services.providers.moneybird.requests.request")
    def test_404_retry_exhausted_returns_last_404(
        self, mock_request: MagicMock, mock_sleep: MagicMock
    ) -> None:
        from orders.services.providers.moneybird import RAW_404_RETRY_BACKOFF, _request_with_retry

        mock_request.return_value = MagicMock(status_code=404, text="record not found")

        result = _request_with_retry("GET", "http://test", {}, retry_on_404=True)
        self.assertEqual(result.status_code, 404)
        # 1 initiele call + 1 per backoff-stap.
        self.assertEqual(mock_request.call_count, 1 + len(RAW_404_RETRY_BACKOFF))

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_ensure_invoice_open_get_opts_in_to_404_retry(self, mock_req: MagicMock) -> None:
        """ensure_invoice_open vraagt op de state-GET expliciet om 404-herkansing."""
        from orders.services.providers.moneybird import ensure_invoice_open

        mock_req.side_effect = [
            MagicMock(status_code=200, json=lambda: {"state": "draft"}),
            MagicMock(status_code=200),
        ]
        ensure_invoice_open(self.config, "inv-1")
        get_call = mock_req.call_args_list[0]
        self.assertTrue(get_call.kwargs.get("retry_on_404"))


class TestConnectionTests(MoneybirdTestBase):
    """Test test_connection()."""

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_success_when_admin_in_list(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(
            status_code=200, json=lambda: [{"id": "123456", "name": "Test"}]
        )
        self.assertTrue(test_connection(self.config))
        # Regressie-vanger: account-niveau URL, geen admin_id in het pad.
        url = mock_req.call_args.args[1]
        self.assertTrue(url.endswith("/administrations.json"))
        self.assertNotIn("/123456/administrations.json", url)

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_failure_on_non_200(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(status_code=401, json=lambda: [])
        self.assertFalse(test_connection(self.config))

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_failure_when_admin_not_accessible(self, mock_req: MagicMock) -> None:
        # Token werkt (200) maar de geconfigureerde administratie zit niet in de lijst.
        mock_req.return_value = MagicMock(status_code=200, json=lambda: [{"id": "999999"}])
        self.assertFalse(test_connection(self.config))


class FetchLedgerAccountsTests(MoneybirdTestBase):
    """fetch_ledger_accounts cachet de grootboeklijst en raakt de mapping niet aan."""

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_writes_cache_and_returns_normalized(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(
            status_code=200,
            json=lambda: [
                {"id": 11, "account_id": "8400", "name": "Omzet brood"},
                {"id": 12, "account_id": "1300", "name": "Tussenrekening"},
            ],
        )
        # Mapping vooraf gevuld: bewijst dat de fetch hem byte-voor-byte laat staan.
        self.config.credentials["ledger_accounts_mapping"] = {"8400": "bestaand-id"}

        result = fetch_ledger_accounts(self.config)

        self.assertEqual(
            self.config.credentials["ledger_accounts"],
            [
                {
                    "id": "11",
                    "account_id": "8400",
                    "name": "Omzet brood",
                    "financial_account_id": "",
                },
                {
                    "id": "12",
                    "account_id": "1300",
                    "name": "Tussenrekening",
                    "financial_account_id": "",
                },
            ],
        )
        self.assertEqual(len(result), 2)
        self.assertEqual(
            self.config.credentials["ledger_accounts_mapping"], {"8400": "bestaand-id"}
        )

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_non_200_raises_and_writes_no_cache(self, mock_req: MagicMock) -> None:
        # Fail-closed: non-200 -> AccountingSyncError, geen halve cache.
        mock_req.return_value = MagicMock(status_code=500, text="boom")
        with self.assertRaises(AccountingSyncError):
            fetch_ledger_accounts(self.config)
        self.assertNotIn("ledger_accounts", self.config.credentials)

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_does_not_save(self, mock_req: MagicMock) -> None:
        # Contract: de caller saved, niet de fetch.
        mock_req.return_value = MagicMock(status_code=200, json=lambda: [])
        with patch.object(self.config, "save") as mock_save:
            fetch_ledger_accounts(self.config)
            mock_save.assert_not_called()


@override_settings(
    MONEYBIRD_CLIENT_ID="test-client-id",
    MONEYBIRD_CLIENT_SECRET="test-secret",
    MONEYBIRD_REDIRECT_URI="https://madeflow.nl/oauth/callback/moneybird/",
)
class OAuthFlowTests(MadeFlowTestCase):
    """Test OAuth start + callback views (Moneybird).

    De callback is cross-domain: de tenant komt uit de HMAC-getekende state, er
    is geen login op de callback-host, en de terug-redirect gaat absoluut naar
    het eigen backoffice-domein (zie docs/features/oauth-callback-crossdomain.md).
    """

    def _valid_state(self) -> str:
        """Maak en bewaar een vers, eenmalig state-nonce voor self.tenant."""
        from core.services.oauth_state import store_oauth_state

        return store_oauth_state(self.tenant.pk, "moneybird", user_id=self.user.pk)

    def _mock_token_post(self) -> MagicMock:
        resp = MagicMock(
            status_code=200,
            json=lambda: {
                "access_token": "at-123",
                "refresh_token": "rt-456",
                "expires_in": 3600,
            },
        )
        resp.raise_for_status = lambda: None
        return resp

    def _fake_api_get(self, url: str, **kwargs: object) -> MagicMock:
        """Side-effect voor requests.get: route op de Moneybird-endpoint in de URL.

        Werkt voor een willekeurig aantal calls (admin/tax/ledger), zodat ook de
        idempotentie-test met twee callbacks niet op een opgebruikte lijst stuit.
        """
        resp = MagicMock(status_code=200)
        resp.raise_for_status = lambda: None
        if "administrations" in url:
            resp.json = lambda: [{"id": "admin-1"}]
        elif "tax_rates" in url:
            resp.json = lambda: [{"id": "tr-1", "percentage": "9.0"}]
        else:  # ledger_accounts en overige
            resp.json = lambda: []
        return resp

    def test_oauth_start_redirects(self) -> None:
        resp = self.client.get("/orders/oauth/start/moneybird/")
        self.assertEqual(resp.status_code, 302)
        url = str(resp.url)  # type: ignore[attr-defined]
        self.assertIn("moneybird.com/oauth/authorize", url)
        self.assertIn("test-client-id", url)
        # Regressie-vanger: zonder `settings`-scope faalt webhook-registratie met
        # 400 "no permission to access settings" (Moneybird-default is alleen
        # `sales_invoices`). Plus de scopes voor de bestaande grootboek-pad.
        self.assertIn("scope=", url)
        self.assertIn("settings", url)
        self.assertIn("sales_invoices", url)

    @patch("orders.services.providers.moneybird._request_with_retry")
    @patch("orders.views.accounting_oauth.register_moneybird_paid_webhook")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    def test_oauth_callback_stores_tokens(
        self,
        mock_get: MagicMock,
        mock_post: MagicMock,
        mock_register: MagicMock,
        mock_ledger: MagicMock,
    ) -> None:
        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get
        mock_ledger.return_value = MagicMock(status_code=200, json=lambda: [])

        resp = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/moneybird/",
            {"code": "auth-code", "state": self._valid_state()},
        )
        self.assertEqual(resp.status_code, 302)

        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertTrue(config.is_active)
        self.assertEqual(config.provider, "moneybird")
        self.assertEqual(get_secret(config.credentials, "access_token"), "at-123")
        self.assertEqual(config.credentials["administration_id"], "admin-1")

    @patch("orders.services.providers.moneybird._request_with_retry")
    @patch("orders.views.accounting_oauth.register_moneybird_paid_webhook")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    def test_oauth_callback_redirects_to_backoffice(
        self,
        mock_get: MagicMock,
        mock_post: MagicMock,
        mock_register: MagicMock,
        mock_ledger: MagicMock,
    ) -> None:
        """Na succes: absolute redirect naar het tenant-backoffice + facturatie-tab."""
        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get
        mock_ledger.return_value = MagicMock(status_code=200, json=lambda: [])

        resp = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/moneybird/",
            {"code": "auth-code", "state": self._valid_state()},
        )
        self.assertEqual(resp.status_code, 302)
        expected_prefix = self.tenant.get_backoffice_url() + "/settings/boekhouding/"
        self.assertTrue(
            str(resp.url).startswith(expected_prefix),  # type: ignore[attr-defined]
            f"redirect {resp.url!r} begint niet met {expected_prefix!r}",  # type: ignore[attr-defined]
        )
        self.assertIn("status=gelukt", str(resp.url))  # type: ignore[attr-defined]

    @patch("orders.services.providers.moneybird._request_with_retry")
    @patch("orders.views.accounting_oauth.register_moneybird_paid_webhook")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    @vereist_app("onboarding")
    def test_oauth_callback_onboarding_return(
        self,
        mock_get: MagicMock,
        mock_post: MagicMock,
        mock_register: MagicMock,
        mock_ledger: MagicMock,
    ) -> None:
        """return_to=onboarding -> terug in de wizard, niet de facturatie-tab."""
        from core.services.oauth_state import store_oauth_state

        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get
        mock_ledger.return_value = MagicMock(status_code=200, json=lambda: [])
        state = store_oauth_state(self.tenant.pk, "moneybird", "onboarding", user_id=self.user.pk)
        resp = oauth_callback_and_finish(
            self.client, "/orders/oauth/callback/moneybird/", {"code": "auth-code", "state": state}
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/onboarding/", str(resp.url))  # type: ignore[attr-defined]
        self.assertNotIn("koppeling=moneybird", str(resp.url))  # type: ignore[attr-defined]

    @override_settings(ALLOWED_HOSTS=["*"])
    @patch("orders.services.providers.moneybird._request_with_retry")
    @patch("orders.views.accounting_oauth.register_moneybird_paid_webhook")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    def test_oauth_callback_cross_domain_no_request_tenant(
        self,
        mock_get: MagicMock,
        mock_post: MagicMock,
        mock_register: MagicMock,
        mock_ledger: MagicMock,
    ) -> None:
        """Regressie-vanger: op madeflow.nl is request.tenant None en is er geen
        ingelogde sessie. De callback moet dan tóch werken via de getekende state:
        geen 404 (route bestaat op de landing-urlconf), geen login-redirect."""
        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get
        mock_ledger.return_value = MagicMock(status_code=200, json=lambda: [])

        anon = Client()  # niet ingelogd, zoals een bezoeker op de callback-host
        resp = oauth_callback_and_finish(
            anon,
            "/oauth/callback/moneybird/",
            {"code": "auth-code", "state": self._valid_state()},
            finish_client=self.client,
            HTTP_HOST=settings.MADEFLOW_DOMAIN,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("/login/", str(resp.url))  # type: ignore[attr-defined]

        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertTrue(config.is_active)
        self.assertEqual(get_secret(config.credentials, "access_token"), "at-123")

    @patch("orders.views.accounting_oauth.requests.post")
    def test_phishing_slachtoffer_niet_ingelogd_slaat_niets_op(self, mock_post: MagicMock) -> None:
        """B1: aanvaller start, slachtoffer keurt goed in een browser zonder sessie
        op deze bakkerij. De afrondstap vraagt om inloggen; er wordt niets ingewisseld."""
        anon = Client()
        resp = oauth_callback_and_finish(
            anon,
            "/orders/oauth/callback/moneybird/",
            {"code": "victim-code", "state": self._valid_state()},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", str(resp.url))  # type: ignore[attr-defined]
        mock_post.assert_not_called()
        self.assertFalse(AccountingConfig.objects.filter(tenant=self.tenant).exists())

    @patch("orders.views.accounting_oauth.requests.post")
    def test_andere_eigenaar_kan_niet_afronden(self, mock_post: MagicMock) -> None:
        """B1: een andere ingelogde eigenaar van dezelfde bakkerij claimt de code niet."""
        from django.contrib.auth import get_user_model

        from core.models import TenantStaff

        other = get_user_model().objects.create_user(username="eigenaar2", password="x")
        TenantStaff.objects.create(tenant=self.tenant, user=other, role=TenantStaff.ROLE_OWNER)
        other_client = Client()
        other_client.force_login(other)
        resp = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/moneybird/",
            {"code": "victim-code", "state": self._valid_state()},
            finish_client=other_client,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("status=mislukt", str(resp.url))  # type: ignore[attr-defined]
        mock_post.assert_not_called()
        self.assertFalse(AccountingConfig.objects.filter(tenant=self.tenant).exists())

    def test_state_zonder_starter_400(self) -> None:
        """Een state zonder starter (oude flow) wordt niet geparkeerd."""
        from core.services.oauth_state import store_oauth_state

        resp = self.client.get(
            "/orders/oauth/callback/moneybird/",
            {"code": "c", "state": store_oauth_state(self.tenant.pk, "moneybird")},
        )
        self.assertEqual(resp.status_code, 400)

    def test_oauth_callback_invalid_state(self) -> None:
        resp = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/moneybird/",
            {"code": "auth-code", "state": "invalid"},
        )
        self.assertEqual(resp.status_code, 400)
        # Fail-closed: geen AccountingConfig aangemaakt bij een ongeldige state.
        self.assertEqual(AccountingConfig.objects.filter(tenant=self.tenant).count(), 0)

    def test_oauth_callback_wrong_provider_nonce(self) -> None:
        """Een nonce gemint voor Exact mag de Moneybird-callback niet passeren
        (provider-match, defense-in-depth)."""
        from core.services.oauth_state import store_oauth_state

        state = store_oauth_state(self.tenant.pk, "exact", user_id=self.user.pk)
        resp = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/moneybird/",
            {"code": "auth-code", "state": state},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(AccountingConfig.objects.filter(tenant=self.tenant).count(), 0)

    @patch("orders.services.providers.moneybird._request_with_retry")
    @patch("orders.views.accounting_oauth.register_moneybird_paid_webhook")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    def test_oauth_callback_idempotent(
        self,
        mock_get: MagicMock,
        mock_post: MagicMock,
        mock_register: MagicMock,
        mock_ledger: MagicMock,
    ) -> None:
        """Een tweede callback ververst dezelfde config zonder dubbele aanmaak."""
        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get
        mock_ledger.return_value = MagicMock(status_code=200, json=lambda: [])

        for _ in range(2):
            resp = oauth_callback_and_finish(
                self.client,
                "/orders/oauth/callback/moneybird/",
                {"code": "auth-code", "state": self._valid_state()},
            )
            self.assertEqual(resp.status_code, 302)

        self.assertEqual(AccountingConfig.objects.filter(tenant=self.tenant).count(), 1)

    @patch("orders.services.providers.moneybird._request_with_retry")
    @patch("orders.views.accounting_oauth.register_moneybird_paid_webhook")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    def test_oauth_callback_state_single_use(
        self,
        mock_get: MagicMock,
        mock_post: MagicMock,
        mock_register: MagicMock,
        mock_ledger: MagicMock,
    ) -> None:
        """Hetzelfde state-nonce kan niet hergebruikt worden (replay -> 400).

        Dit is de kern van de security-fix: na één gebruik is het nonce
        geconsumeerd, dus een tweede callback met dezelfde state faalt closed.
        """
        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get
        mock_ledger.return_value = MagicMock(status_code=200, json=lambda: [])

        state = self._valid_state()
        first = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/moneybird/",
            {"code": "auth-code", "state": state},
        )
        self.assertEqual(first.status_code, 302)

        second = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/moneybird/",
            {"code": "auth-code", "state": state},
        )
        self.assertEqual(second.status_code, 400)

    @patch("orders.services.providers.moneybird._request_with_retry")
    @patch("orders.views.accounting_oauth.register_moneybird_paid_webhook")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    def test_connect_still_sets_cache_and_automatch_after_extraction(
        self,
        mock_get: MagicMock,
        mock_post: MagicMock,
        mock_register: MagicMock,
        mock_ledger: MagicMock,
    ) -> None:
        """Regressie na de fetch-extractie (COMMIT_1): de connect zet nog steeds de
        dropdown-cache EN draait auto-match op de mapping. De fetch zit nu in de
        provider-laag, de auto-match nog in de callback - samen identiek aan voor."""
        from products.models import ProductCategory

        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8400"
        )
        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get
        mock_ledger.return_value = MagicMock(
            status_code=200,
            json=lambda: [
                {"id": "mb-omzet", "account_id": "8400", "name": "Omzet brood"},
                {"id": "mb-1300", "account_id": "1300", "name": "Tussenrekening"},
            ],
        )

        resp = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/moneybird/",
            {"code": "auth-code", "state": self._valid_state()},
        )
        self.assertEqual(resp.status_code, 302)

        config = AccountingConfig.objects.get(tenant=self.tenant)
        # (a) dropdown-cache gezet met de genormaliseerde lijst.
        self.assertEqual(
            config.credentials["ledger_accounts"],
            [
                {
                    "id": "mb-omzet",
                    "account_id": "8400",
                    "name": "Omzet brood",
                    "financial_account_id": "",
                },
                {
                    "id": "mb-1300",
                    "account_id": "1300",
                    "name": "Tussenrekening",
                    "financial_account_id": "",
                },
            ],
        )
        # (b) auto-match draaide: categorie 8400 + systeemrekening 1300 gekoppeld.
        self.assertEqual(
            config.credentials["ledger_accounts_mapping"],
            {"8400": "mb-omzet", "1300": "mb-1300"},
        )


@override_settings(MADEFLOW_DOMAIN="madeflow.nl")
class RegisterMoneybirdPaidWebhookTests(MadeFlowTestCase):
    """Tests voor register_moneybird_paid_webhook (service-laag, gemockt HTTP)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test-at",
                "refresh_token": "test-rt",
                "expires_at": 9999999999,
                "administration_id": "admin-1",
            },
        )

    @patch("orders.services.accounting_oauth.requests.post")
    def test_registers_webhook_and_saves_token(self, mock_post: MagicMock) -> None:
        from orders.services.accounting_oauth import register_moneybird_paid_webhook

        resp = MagicMock(status_code=201, json=lambda: {"id": "wh-1", "token": "secret-token-xyz"})
        resp.raise_for_status = lambda: None
        mock_post.return_value = resp

        register_moneybird_paid_webhook(self.config)

        # Payload + URL klopt: Moneybird wil top-level velden (geen wrapper) en
        # `enabled_events`, niet `events` (bevestigd via developer.moneybird.com).
        url = mock_post.call_args.args[0]
        self.assertIn("/admin-1/webhooks.json", url)
        payload = mock_post.call_args.kwargs["json"]
        self.assertNotIn("webhook", payload)
        self.assertEqual(payload["enabled_events"], ["sales_invoice_state_changed_to_paid"])
        self.assertEqual(payload["url"], "https://madeflow.nl/webhooks/moneybird/invoice-paid/")

        # Token opgeslagen
        self.config.refresh_from_db()
        self.assertEqual(self.config.webhook_token, "secret-token-xyz")

    @override_settings(WEBHOOK_HOST="customers.example.com")
    @patch("orders.services.accounting_oauth.requests.post")
    def test_webhook_host_per_installatie(self, mock_post: MagicMock) -> None:
        """PLAN_KLANTENLAAG_SCHEIDING: de klantenlaag registreert op haar eigen host."""
        from orders.services.accounting_oauth import register_moneybird_paid_webhook

        resp = MagicMock(status_code=201, json=lambda: {"id": "wh-1", "token": "t"})
        resp.raise_for_status = lambda: None
        mock_post.return_value = resp

        register_moneybird_paid_webhook(self.config)

        self.assertEqual(
            mock_post.call_args.kwargs["json"]["url"],
            "https://customers.example.com/webhooks/moneybird/invoice-paid/",
        )

    @patch("orders.services.accounting_oauth.requests.post")
    def test_idempotent_skips_when_token_already_set(self, mock_post: MagicMock) -> None:
        from orders.services.accounting_oauth import register_moneybird_paid_webhook

        self.config.webhook_token = "bestaand-token"
        self.config.save(update_fields=["webhook_token"])

        register_moneybird_paid_webhook(self.config)

        mock_post.assert_not_called()
        self.config.refresh_from_db()
        self.assertEqual(self.config.webhook_token, "bestaand-token")

    @patch("orders.services.accounting_oauth.requests.post")
    def test_no_admin_id_early_return(self, mock_post: MagicMock) -> None:
        from orders.services.accounting_oauth import register_moneybird_paid_webhook

        self.config.credentials = {"access_token": "test-at", "expires_at": 9999999999}
        self.config.save(update_fields=["credentials"])

        register_moneybird_paid_webhook(self.config)

        mock_post.assert_not_called()
        self.config.refresh_from_db()
        self.assertEqual(self.config.webhook_token, "")

    @patch("orders.services.accounting_oauth.requests.post")
    def test_registration_failure_is_fail_open(self, mock_post: MagicMock) -> None:
        """Mislukte registratie -> geen exception naar buiten, token niet opgeslagen,
        koppeling-state ongemoeid (caller-flow gaat door)."""
        from orders.services.accounting_oauth import register_moneybird_paid_webhook

        mock_post.side_effect = Exception("Moneybird is down")

        # Geen exception
        register_moneybird_paid_webhook(self.config)

        self.config.refresh_from_db()
        self.assertEqual(self.config.webhook_token, "")
        self.assertTrue(self.config.is_active)

    @patch("orders.services.accounting_oauth.requests.post")
    def test_token_not_logged(self, mock_post: MagicMock) -> None:
        """Het webhook-token mag in geen enkele log-regel voorkomen."""
        from orders.services.accounting_oauth import register_moneybird_paid_webhook

        secret = "supersecrettoken-NEVER-LOG-ME"
        resp = MagicMock(status_code=201, json=lambda: {"id": "wh-1", "token": secret})
        resp.raise_for_status = lambda: None
        mock_post.return_value = resp

        with self.assertLogs("orders.services.accounting_oauth", level="DEBUG") as cm:
            register_moneybird_paid_webhook(self.config)

        for record in cm.records:
            self.assertNotIn(secret, record.getMessage())
            for arg in record.args or ():
                self.assertNotIn(secret, str(arg))

    @patch("orders.views.accounting_oauth.register_moneybird_paid_webhook")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    @override_settings(
        MONEYBIRD_CLIENT_ID="test-client-id",
        MONEYBIRD_CLIENT_SECRET="test-secret",
        MONEYBIRD_REDIRECT_URI="https://madeflow.nl/oauth/callback/moneybird/",
    )
    def test_callback_calls_register_once_on_success(
        self, mock_get: MagicMock, mock_post: MagicMock, mock_register: MagicMock
    ) -> None:
        """Integration: de succesvolle OAuth-callback roept register_moneybird_paid_webhook aan."""
        from core.services.oauth_state import store_oauth_state

        # state-nonce
        state = store_oauth_state(self.tenant.pk, "moneybird", user_id=self.user.pk)

        # token-exchange mock
        token_resp = MagicMock(
            status_code=200,
            json=lambda: {"access_token": "at-x", "refresh_token": "rt-y", "expires_in": 3600},
        )
        token_resp.raise_for_status = lambda: None
        mock_post.return_value = token_resp

        # admin/tax/ledger mocks (zelfde stijl als OAuthFlowTests)
        def fake_get(url: str, **kwargs: object) -> MagicMock:
            resp = MagicMock(status_code=200)
            resp.raise_for_status = lambda: None
            if "administrations" in url:
                resp.json = lambda: [{"id": "admin-1"}]
            elif "tax_rates" in url:
                resp.json = lambda: []
            else:
                resp.json = lambda: []
            return resp

        mock_get.side_effect = fake_get

        resp = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/moneybird/",
            {"code": "auth-code", "state": state},
        )
        self.assertEqual(resp.status_code, 302)
        mock_register.assert_called_once()
        # De config waar 'ie mee aangeroepen wordt is een AccountingConfig voor onze tenant.
        called_config = mock_register.call_args.args[0]
        self.assertEqual(called_config.tenant_id, self.tenant.pk)
