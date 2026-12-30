"""Tests for Exact Online provider — mocked API responses."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.conf import settings
from django.test import Client, override_settings

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase, vereist_app
from core.test_oauth import oauth_callback_and_finish
from orders.models import AccountingConfig
from orders.services.accounting_credentials import get_secret
from orders.services.providers.exact import fetch_ledger_accounts, test_connection
from orders.tests_exact_fixtures import (
    GL,
    GL_ACCOUNTS,
    JOURNALS,
    VAT_CODES,
    attach_token_chain,
)
from orders.tests_provider_fixtures import make_recipient_snapshot


class ExactTestBase(MadeFlowTestCase):
    """Base with configured AccountingConfig for Exact Online."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": "12345"},
        )
        attach_token_chain(self.config)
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
                    "product_id": 1,
                    "quantity": 3,
                    "unit_price": "2.00",
                    "line_total": "6.00",
                    "line_tax": "0.54",
                    "tax_rate": "0.09",
                    "is_shipping": False,
                },
            ],
            "vat_breakdown": [
                {"rate": "0.09", "rate_display": "9%", "base": "6.00", "amount": "0.54"},
            ],
        }


# Facturen en creditnota's hebben eigen tests in orders/tests_exact_invoices.py.


class TestConnectionTests(ExactTestBase):
    """Test test_connection()."""

    @patch("orders.services.providers.exact._request_with_retry")
    def test_success(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(status_code=200)
        self.assertTrue(test_connection(self.config))

    @patch("orders.services.providers.exact._request_with_retry")
    def test_failure(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(status_code=401)
        self.assertFalse(test_connection(self.config))


class FetchLedgerAccountsTests(ExactTestBase):
    """fetch_ledger_accounts cachet de GLAccounts-lijst en raakt de mapping niet aan."""

    @patch("orders.services.providers.exact._request_with_retry")
    def test_writes_cache_and_returns_normalized(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "d": {
                    "results": [
                        {"ID": "ex-omzet", "Code": "8000", "Description": "Omzet"},
                        {"ID": "ex-1300", "Code": "1300", "Description": "Debiteuren"},
                    ]
                }
            },
        )
        # Mapping vooraf gevuld: bewijst dat de fetch hem byte-voor-byte laat staan.
        self.config.credentials["ledger_accounts_mapping"] = {"8000": "bestaand-id"}

        result = fetch_ledger_accounts(self.config)

        self.assertEqual(
            self.config.credentials["ledger_accounts"],
            [
                {"id": "ex-omzet", "code": "8000", "name": "Omzet", "type": 0},
                {"id": "ex-1300", "code": "1300", "name": "Debiteuren", "type": 0},
            ],
        )
        self.assertEqual(len(result), 2)
        self.assertEqual(
            self.config.credentials["ledger_accounts_mapping"], {"8000": "bestaand-id"}
        )

    @patch("orders.services.providers.exact._request_with_retry")
    def test_non_200_raises_and_writes_no_cache(self, mock_req: MagicMock) -> None:
        # Fail-closed: non-200 -> AccountingSyncError, geen halve cache.
        mock_req.return_value = MagicMock(status_code=500, text="boom")
        with self.assertRaises(AccountingSyncError):
            fetch_ledger_accounts(self.config)
        self.assertNotIn("ledger_accounts", self.config.credentials)

    @patch("orders.services.providers.exact._request_with_retry")
    def test_does_not_save(self, mock_req: MagicMock) -> None:
        # Contract: de caller saved, niet de fetch.
        mock_req.return_value = MagicMock(status_code=200, json=lambda: {"d": {"results": []}})
        with patch.object(self.config, "save") as mock_save:
            fetch_ledger_accounts(self.config)
            mock_save.assert_not_called()


@override_settings(
    EXACT_CLIENT_ID="test-exact-id",
    EXACT_CLIENT_SECRET="test-exact-secret",
    EXACT_REDIRECT_URI="https://madeflow.nl/oauth/callback/exact/",
)
class ExactOAuthFlowTests(MadeFlowTestCase):
    """Test Exact OAuth start + callback (cross-domain, eenmalig state-nonce).

    Spiegel van Moneybird ``OAuthFlowTests``: tenant uit het nonce, geen login op
    de callback-host, terug-redirect absoluut naar het eigen backoffice-domein.
    """

    def setUp(self) -> None:
        super().setUp()
        patcher = patch(
            "orders.services.exact_connect.get_rows",
            return_value=[{"Code": 3100, "Description": "Testbakkerij", "CustomerName": "Test"}],
        )
        self.divisions = patcher.start()
        self.addCleanup(patcher.stop)

        # De rekeningen, dagboeken en btw-codes zoals Exact ze teruggeeft (alle pagina's).
        def lists(config: object, path: str) -> list[dict[str, object]]:
            if path.startswith("financial/Journals"):
                return list(JOURNALS)
            if path.startswith("vat/VATCodes"):
                return list(VAT_CODES)
            return list(GL_ACCOUNTS)

        lists_patcher = patch(
            "orders.services.providers.exact_setup.client.get_rows", side_effect=lists
        )
        lists_patcher.start()
        self.addCleanup(lists_patcher.stop)
        # Opnieuw koppelen met de administratie die al vastlag; een eerste koppeling kiest de
        # eigenaar zelf (orders.tests_services_exact_connect).
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=False,
            credentials={"division_bound": "3100"},
        )

    def _valid_state(self) -> str:
        from core.services.oauth_state import store_oauth_state

        return store_oauth_state(self.tenant.pk, "exact", user_id=self.user.pk)

    def _mock_token_post(self) -> MagicMock:
        resp = MagicMock(
            status_code=200,
            json=lambda: {
                "access_token": "at-exact",
                "refresh_token": "rt-exact",
                "expires_in": 600,
            },
        )
        resp.raise_for_status = lambda: None
        return resp

    def _fake_api_get(self, url: str, **kwargs: object) -> MagicMock:
        resp = MagicMock(status_code=200)
        resp.raise_for_status = lambda: None
        if "current/Me" in url:
            resp.json = lambda: {
                "d": {"results": [{"CurrentDivision": 3100, "UserID": "nep-exact-gebruiker"}]}
            }
        else:  # GLAccounts en overige
            resp.json = lambda: {"d": {"results": []}}
        return resp

    def test_oauth_start_redirects(self) -> None:
        resp = self.client.get("/orders/oauth/start/exact/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("exactonline.nl", str(resp.url))  # type: ignore[attr-defined]
        self.assertIn("test-exact-id", str(resp.url))  # type: ignore[attr-defined]

    @patch("orders.services.providers.exact._request_with_retry")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    def test_oauth_callback_stores_tokens(
        self, mock_get: MagicMock, mock_post: MagicMock, mock_ledger: MagicMock
    ) -> None:
        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get
        mock_ledger.return_value = MagicMock(status_code=200, json=lambda: {"d": {"results": []}})

        resp = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/exact/",
            {"code": "auth-code", "state": self._valid_state()},
        )
        self.assertEqual(resp.status_code, 302)

        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertTrue(config.is_active)
        self.assertEqual(config.provider, "exact")
        assert config.exact_token_chain is not None
        self.assertEqual(get_secret(config.exact_token_chain.tokens, "access_token"), "at-exact")
        self.assertNotIn("access_token", config.credentials)
        self.assertEqual(config.credentials["division"], "3100")

    @patch("orders.services.providers.exact_rights.check_rights")
    @patch("orders.services.providers.exact._request_with_retry")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    def test_oauth_callback_controleert_de_rechten_direct(
        self,
        mock_get: MagicMock,
        mock_post: MagicMock,
        mock_ledger: MagicMock,
        check: MagicMock,
    ) -> None:
        """W2b (proef testserver 2 dec): na koppelen staat de rechtencontrole er al."""
        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get
        mock_ledger.return_value = MagicMock(status_code=200, json=lambda: {"d": {"results": []}})
        oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/exact/",
            {"code": "auth-code", "state": self._valid_state()},
        )
        check.assert_called_once()

    @patch("orders.services.providers.exact._request_with_retry")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    def test_oauth_callback_redirects_to_backoffice(
        self, mock_get: MagicMock, mock_post: MagicMock, mock_ledger: MagicMock
    ) -> None:
        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get
        mock_ledger.return_value = MagicMock(status_code=200, json=lambda: {"d": {"results": []}})

        resp = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/exact/",
            {"code": "auth-code", "state": self._valid_state()},
        )
        self.assertEqual(resp.status_code, 302)
        expected_prefix = self.tenant.get_backoffice_url() + "/settings/boekhouding/"
        self.assertTrue(
            str(resp.url).startswith(expected_prefix),  # type: ignore[attr-defined]
            f"redirect {resp.url!r} begint niet met {expected_prefix!r}",  # type: ignore[attr-defined]
        )
        self.assertIn("status=gelukt", str(resp.url))  # type: ignore[attr-defined]

    @patch("orders.services.providers.exact._request_with_retry")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    @vereist_app("onboarding")
    def test_oauth_callback_onboarding_return(
        self, mock_get: MagicMock, mock_post: MagicMock, mock_ledger: MagicMock
    ) -> None:
        """return_to=onboarding -> terug in de wizard, niet de facturatie-tab."""
        from core.services.oauth_state import store_oauth_state

        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get
        mock_ledger.return_value = MagicMock(status_code=200, json=lambda: {"d": {"results": []}})
        state = store_oauth_state(self.tenant.pk, "exact", "onboarding", user_id=self.user.pk)
        resp = oauth_callback_and_finish(
            self.client, "/orders/oauth/callback/exact/", {"code": "auth-code", "state": state}
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/onboarding/", str(resp.url))  # type: ignore[attr-defined]
        self.assertNotIn("koppeling=exact", str(resp.url))  # type: ignore[attr-defined]

    @override_settings(ALLOWED_HOSTS=["*"])
    @patch("orders.services.providers.exact._request_with_retry")
    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    def test_oauth_callback_cross_domain_no_request_tenant(
        self, mock_get: MagicMock, mock_post: MagicMock, mock_ledger: MagicMock
    ) -> None:
        """Regressie-vanger: op madeflow.nl is request.tenant None en is er geen
        ingelogde sessie. De Exact-callback werkt dan via het getekende nonce:
        geen 404 (route bestaat op de landing-urlconf), geen login-redirect."""
        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get
        mock_ledger.return_value = MagicMock(status_code=200, json=lambda: {"d": {"results": []}})

        anon = Client()
        resp = oauth_callback_and_finish(
            anon,
            "/oauth/callback/exact/",
            {"code": "auth-code", "state": self._valid_state()},
            finish_client=self.client,
            HTTP_HOST=settings.MADEFLOW_DOMAIN,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("/login/", str(resp.url))  # type: ignore[attr-defined]

        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertTrue(config.is_active)
        assert config.exact_token_chain is not None
        self.assertEqual(get_secret(config.exact_token_chain.tokens, "access_token"), "at-exact")
        self.assertNotIn("access_token", config.credentials)

    def test_oauth_callback_invalid_state(self) -> None:
        resp = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/exact/",
            {"code": "auth-code", "state": "invalid"},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(
            AccountingConfig.objects.filter(tenant=self.tenant, is_active=True).count(), 0
        )

    def test_oauth_callback_wrong_provider_nonce(self) -> None:
        """Een nonce gemint voor Moneybird mag de Exact-callback niet passeren
        (provider-match, defense-in-depth)."""
        from core.services.oauth_state import store_oauth_state

        state = store_oauth_state(self.tenant.pk, "moneybird", user_id=self.user.pk)
        resp = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/exact/",
            {"code": "auth-code", "state": state},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(
            AccountingConfig.objects.filter(tenant=self.tenant, is_active=True).count(), 0
        )

    @patch("orders.views.accounting_oauth.requests.post")
    @patch("orders.views.accounting_oauth.requests.get")
    def test_na_koppelen_staan_de_lijsten_er_en_opent_de_boekhoudtab(
        self, mock_get: MagicMock, mock_post: MagicMock
    ) -> None:
        """Regressie koude blik 21 nov 2026: de koppelflow vulde de rekeningen zonder type en
        met één pagina, waarna de inrichtkaart crashte. Nu via de inrichting: met type."""
        from django.urls import reverse

        from orders.services.providers import exact_setup
        from products.models import ProductCategory

        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8000"
        )
        mock_post.return_value = self._mock_token_post()
        mock_get.side_effect = self._fake_api_get

        resp = oauth_callback_and_finish(
            self.client,
            "/orders/oauth/callback/exact/",
            {"code": "auth-code", "state": self._valid_state()},
        )
        self.assertEqual(resp.status_code, 302)

        config = AccountingConfig.objects.get(tenant=self.tenant)
        accounts = config.credentials[exact_setup.ACCOUNTS_KEY]
        self.assertEqual(len(accounts), len(GL_ACCOUNTS))
        self.assertTrue(all("type" in a for a in accounts))
        self.assertTrue(config.credentials[exact_setup.JOURNALS_KEY])
        # Categorie op nummer gekoppeld; de vaste rollen (1300, 1600) bewust niet.
        self.assertEqual(config.credentials["ledger_accounts_mapping"], {"8000": GL["8000"]})
        tab = self.client.get(reverse("core:settings_tab", kwargs={"tab": "boekhouding"}))
        self.assertEqual(tab.status_code, 200)
        self.assertContains(tab, "MadeFlow boekt nog niets in Exact Online.")
