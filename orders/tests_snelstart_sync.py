"""Tests for SnelStart provider — mocked API responses."""

from __future__ import annotations

import time
from typing import Any, cast
from unittest.mock import MagicMock, patch

from django.test import override_settings

from core.exceptions import AccountingSyncError
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.accounting_credentials import get_secret
from orders.services.providers.snelstart import (
    _find_relation_by_email,
    _get_headers,
    _request_with_retry,
    push_daily_revenue,
    push_relation,
    test_connection,
)
from orders.tests_provider_fixtures import make_recipient_snapshot


class SnelStartTestBase(MadeFlowTestCase):
    """Base with configured AccountingConfig for SnelStart."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "primary_key": "pk-test",
                "client_key": "ck-test",
                "bearer_token": "bt-test",
                # Verre toekomst: voorkomt dat de TTL-check in _get_headers een
                # (niet-gemockte) token-refetch triggert tijdens payload-tests.
                "bearer_token_expires_at": int(time.time()) + 100_000,
                # Gecachte btwtarieven (sinds COMMIT_3 leest _map_vat_code hieruit).
                "tax_rates_cache": [
                    {"id": "btw-geen", "btwSoort": "Geen", "btwPercentage": 0.0},
                    {"id": "btw-laag", "btwSoort": "Laag", "btwPercentage": 9.0},
                    {"id": "btw-hoog", "btwSoort": "Hoog", "btwPercentage": 21.0},
                ],
            },
        )
        self.export_dict = {
            "invoice_number": "MF-2026-0001",
            "invoice_date": "2026-03-31",
            "currency": "EUR",
            "recipient": make_recipient_snapshot(person="Test Klant", email="klant@example.com"),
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


class AuthTests(SnelStartTestBase):
    """Test bearer token auth flow."""

    @patch("orders.services.providers.snelstart.requests.request")
    def test_fetch_bearer_token(self, mock_post: MagicMock) -> None:
        from orders.services.providers.snelstart import _fetch_bearer_token

        self.config.credentials["bearer_token"] = ""
        self.config.save(update_fields=["credentials"])

        mock_post.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "access_token": "new-bearer-token",
                "token_type": "bearer",
                "expires_in": 3599,
            },
        )
        mock_post.return_value.raise_for_status = lambda: None

        token = _fetch_bearer_token(self.config)
        self.assertEqual(token, "new-bearer-token")
        # Auth-server van SnelStart, sleutel in de body met grant_type=clientkey.
        self.assertEqual(
            mock_post.call_args.args[:2], ("POST", "https://auth.snelstart.nl/b2b/token")
        )
        self.assertEqual(mock_post.call_args.kwargs["data"]["grant_type"], "clientkey")
        self.assertIn("clientkey", mock_post.call_args.kwargs["data"])
        self.config.refresh_from_db()
        self.assertEqual(get_secret(self.config.credentials, "bearer_token"), "new-bearer-token")
        # expires_at wordt als integer epoch-seconden in de toekomst opgeslagen.
        expires_at = self.config.credentials["bearer_token_expires_at"]
        self.assertIsInstance(expires_at, int)
        self.assertGreater(expires_at, int(time.time()))

    @patch("orders.services.providers.snelstart.requests.request")
    def test_token_without_access_token_raises(self, mock_post: MagicMock) -> None:
        """Een antwoord zonder access_token is een fout, geen leeg token."""
        from orders.services.providers.snelstart import _fetch_bearer_token

        mock_post.return_value = MagicMock(status_code=200, json=lambda: {"error": "invalid_grant"})
        mock_post.return_value.raise_for_status = lambda: None
        with self.assertRaises(AccountingSyncError):
            _fetch_bearer_token(self.config)

    @patch("orders.services.providers.snelstart.requests.request")
    def test_token_lifetime_follows_expires_in(self, mock_post: MagicMock) -> None:
        """De vervaltijd volgt expires_in min vijf minuten marge."""
        from orders.services.providers.snelstart import _fetch_bearer_token

        mock_post.return_value = MagicMock(
            status_code=200, json=lambda: {"access_token": "t", "expires_in": 3599}
        )
        mock_post.return_value.raise_for_status = lambda: None
        before = int(time.time())
        _fetch_bearer_token(self.config)
        expires_at = self.config.credentials["bearer_token_expires_at"]
        self.assertGreaterEqual(expires_at, before + 3299)
        self.assertLessEqual(expires_at, int(time.time()) + 3299)


class KeyRefusedTests(SnelStartTestBase):
    """Een geweigerde koppelsleutel staat op de koppelkaart (3 dec 2026)."""

    def _fetch(self, status: int) -> None:
        import requests

        from orders.services.providers.snelstart import _fetch_bearer_token

        resp = requests.Response()
        resp.status_code = status
        resp._content = b'{"access_token": "t", "expires_in": 3599}'
        with patch("orders.services.providers.snelstart.requests.request", return_value=resp):
            if status == 200:
                _fetch_bearer_token(self.config)
            else:
                with self.assertRaises(AccountingSyncError) as caught:
                    _fetch_bearer_token(self.config)
                self.assertEqual(caught.exception.status_code, status)
        self.config.refresh_from_db()

    def test_refused_key_is_shown_until_a_token_comes(self) -> None:
        from orders.services.providers.snelstart import KEY_REFUSED

        for status in (400, 401):
            self._fetch(status)
            self.assertEqual(self.config.last_error, KEY_REFUSED)
            self.assertTrue(self.config.is_active)
            self._fetch(200)
            self.assertEqual(self.config.last_error, "")

    def test_outage_says_nothing_about_the_key(self) -> None:
        for status in (429, 503):
            self._fetch(status)
            self.assertEqual(self.config.last_error, "")

    def test_a_token_leaves_another_message_alone(self) -> None:
        self.config.last_error = "MadeFlow boekt nog niets in SnelStart."
        self.config.save(update_fields=["last_error"])
        self._fetch(200)
        self.assertEqual(self.config.last_error, "MadeFlow boekt nog niets in SnelStart.")


class PlatformKeyTests(SnelStartTestBase):
    """De platformsleutel van SnelStart wisselt voor alle bakkerijen tegelijk (3 dec 2026)."""

    KEY = "Ocp-Apim-Subscription-Key"

    def test_a_renewed_platform_key_reaches_existing_couplings(self) -> None:
        with override_settings(SNELSTART_PRIMARY_KEY="pk-nieuw"):
            self.assertEqual(_get_headers(self.config)[self.KEY], "pk-nieuw")

    def test_without_the_setting_the_stored_key_counts(self) -> None:
        with override_settings(SNELSTART_PRIMARY_KEY=""):
            self.assertEqual(_get_headers(self.config)[self.KEY], "pk-test")


class TokenRefreshTests(SnelStartTestBase):
    """Test TTL-caching in _get_headers + 401-retry in _request_with_retry."""

    def _set_expiry(self, seconds_from_now: int) -> None:
        self.config.credentials["bearer_token_expires_at"] = int(time.time()) + seconds_from_now
        self.config.save(update_fields=["credentials"])

    @patch("orders.services.providers.snelstart._fetch_bearer_token")
    def test_no_refetch_when_token_fresh(self, mock_fetch: MagicMock) -> None:
        """Bearer aanwezig + TTL ruim in toekomst -> geen refetch."""
        self._set_expiry(100_000)
        headers = _get_headers(self.config)
        mock_fetch.assert_not_called()
        self.assertEqual(headers["Authorization"], "Bearer bt-test")

    @patch("orders.services.providers.snelstart._fetch_bearer_token")
    def test_refetch_when_ttl_within_margin(self, mock_fetch: MagicMock) -> None:
        """TTL binnen 60s-marge -> refetch."""
        mock_fetch.return_value = "fresh"
        self._set_expiry(30)
        headers = _get_headers(self.config)
        mock_fetch.assert_called_once()
        self.assertEqual(headers["Authorization"], "Bearer fresh")

    @patch("orders.services.providers.snelstart._fetch_bearer_token")
    def test_refetch_when_bearer_empty(self, mock_fetch: MagicMock) -> None:
        """Lege bearer -> refetch (behoud van het oorspronkelijke gedrag)."""
        mock_fetch.return_value = "fresh"
        self.config.credentials["bearer_token"] = ""
        self._set_expiry(100_000)
        headers = _get_headers(self.config)
        mock_fetch.assert_called_once()
        self.assertEqual(headers["Authorization"], "Bearer fresh")

    @patch("orders.services.providers.snelstart._fetch_bearer_token")
    @patch("orders.services.providers.snelstart.requests.request")
    def test_retries_once_on_401_then_succeeds(
        self, mock_request: MagicMock, mock_fetch: MagicMock
    ) -> None:
        """Eerste call 401 -> verse token -> tweede call 200 -> succes (1 retry)."""
        mock_fetch.return_value = "fresh-token"
        mock_request.side_effect = [
            MagicMock(status_code=401),
            MagicMock(status_code=200),
        ]
        headers = {"Authorization": "Bearer stale", "Ocp-Apim-Subscription-Key": "pk-test"}

        resp = _request_with_retry(
            "GET", "https://b2bapi.snelstart.nl/v2/echo", headers, self.config, timeout=10
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_request.call_count, 2)
        mock_fetch.assert_called_once()
        retry_headers = mock_request.call_args.kwargs["headers"]
        self.assertEqual(retry_headers["Authorization"], "Bearer fresh-token")

    @patch("orders.services.providers.snelstart._fetch_bearer_token")
    @patch("orders.services.providers.snelstart.requests.request")
    def test_double_401_raises_no_infinite_loop(
        self, mock_request: MagicMock, mock_fetch: MagicMock
    ) -> None:
        """Twee keer 401 -> AccountingSyncError, precies 2 calls (geen loop)."""
        mock_fetch.return_value = "fresh-token"
        mock_request.return_value = MagicMock(status_code=401)
        headers = {"Authorization": "Bearer stale", "Ocp-Apim-Subscription-Key": "pk-test"}

        with self.assertRaises(AccountingSyncError):
            _request_with_retry(
                "GET", "https://b2bapi.snelstart.nl/v2/echo", headers, self.config, timeout=10
            )

        self.assertEqual(mock_request.call_count, 2)


class TestConnectionTests(SnelStartTestBase):
    """Test test_connection()."""

    @patch("orders.services.providers.snelstart.requests.request")
    def test_success(self, mock_request: MagicMock) -> None:
        mock_request.return_value = MagicMock(status_code=200)
        self.assertTrue(test_connection(self.config))

    @patch("orders.services.providers.snelstart._fetch_bearer_token")
    @patch("orders.services.providers.snelstart.requests.request")
    def test_failure(self, mock_request: MagicMock, mock_fetch: MagicMock) -> None:
        """401 op echo -> retry met verse token -> nog 401 -> False (geen crash)."""
        mock_fetch.return_value = "fresh"
        mock_request.return_value = MagicMock(status_code=401)
        self.assertFalse(test_connection(self.config))


class PushRelationTests(SnelStartTestBase):
    """Test push_relation() / _find_relation_by_email() — dedup + URL-encoding."""

    @patch("orders.services.providers.snelstart.requests.request")
    def test_creates_new_relation_when_not_found(self, mock_request: MagicMock) -> None:
        """GET geen match -> POST /relaties -> returnt nieuwe id."""
        mock_request.side_effect = [
            MagicMock(status_code=200, json=lambda: []),  # find: geen match
            MagicMock(status_code=201, json=lambda: {"id": "rel-new"}),  # create
        ]

        rel_id = push_relation(
            self.config,
            cast(
                dict[str, Any],
                make_recipient_snapshot(person="Nieuw", email="nieuw@example.com"),
            ),
        )

        self.assertEqual(rel_id, "rel-new")
        self.assertEqual(mock_request.call_count, 2)
        method, url = mock_request.call_args.args[0], mock_request.call_args.args[1]
        self.assertEqual(method, "POST")
        self.assertTrue(url.endswith("/relaties"))
        payload = mock_request.call_args.kwargs.get("json") or mock_request.call_args[1].get("json")
        self.assertEqual(payload["email"], "nieuw@example.com")
        self.assertEqual(payload["relatiesoort"], ["Klant"])

    @patch("orders.services.providers.snelstart.requests.request")
    def test_reuses_existing_relation(self, mock_request: MagicMock) -> None:
        """GET match -> returnt bestaande id, geen tweede call (geen duplicate)."""
        mock_request.return_value = MagicMock(
            status_code=200,
            json=lambda: [{"id": "rel-existing", "email": "klant@example.com"}],
        )

        rel_id = push_relation(
            self.config,
            cast(dict[str, Any], make_recipient_snapshot(email="klant@example.com")),
        )

        self.assertEqual(rel_id, "rel-existing")
        self.assertEqual(mock_request.call_count, 1)  # alleen de GET, geen create-POST

    @patch("orders.services.providers.snelstart.requests.request")
    def test_lookup_uses_the_documented_property_name(self, mock_request: MagicMock) -> None:
        """Veldnamen zijn hoofdlettergevoelig: ``email eq`` gaf 400 (proef 3 dec 2026)."""
        from urllib.parse import parse_qs, urlparse

        mock_request.return_value = MagicMock(status_code=200, json=lambda: [])
        _find_relation_by_email(self.config, "bart@example.com")
        query = parse_qs(urlparse(mock_request.call_args.args[1]).query)
        self.assertEqual(query["$filter"], ["Email eq 'bart@example.com'"])

    def test_every_snelstart_filter_starts_with_a_capital(self) -> None:
        """Bewaker: de portaalpagina "Filters & Odata" eist UpperCamelCase voor elk veld."""
        import re
        from pathlib import Path

        import orders.services.providers as providers

        found = []
        for path in sorted(Path(str(providers.__file__)).parent.glob("snelstart*.py")):
            found += re.findall(r'f"([A-Za-z/]+) (?:eq|ge|gt|lt|le) ', path.read_text())
        self.assertIn("Email", found)
        self.assertEqual([name for name in found if not name[0].isupper()], [])

    @patch("orders.services.providers.snelstart.requests.request")
    def test_email_with_plus_space_quote_is_url_encoded(self, mock_request: MagicMock) -> None:
        """`+`, spatie en quote in email mogen de $filter-query niet breken."""
        mock_request.return_value = MagicMock(status_code=200, json=lambda: [])

        _find_relation_by_email(self.config, "jan +o'brien@example.com")

        url = mock_request.call_args.args[1]
        # Raw onveilige tekens mogen niet onge-encode in de URL staan.
        self.assertNotIn(" ", url)
        self.assertNotIn("'", url)
        # OData-quote in de waarde is verdubbeld voor encoding ('' -> %27%27).
        self.assertIn("%27%27", url)

    @patch("orders.services.providers.snelstart.requests.request")
    def test_injection_email_is_encoded_not_raw(self, mock_request: MagicMock) -> None:
        """Injectie-poging komt ge-encode mee, niet als rauwe query-breker."""
        mock_request.return_value = MagicMock(status_code=200, json=lambda: [])

        _find_relation_by_email(self.config, "x'); DROP TABLE relaties; --@e.nl")

        url = mock_request.call_args.args[1]
        self.assertNotIn("'", url)
        self.assertNotIn(" ", url)
        self.assertNotIn("DROP TABLE relaties", url)

    @patch("orders.services.providers.snelstart.requests.request")
    def test_failed_lookup_never_creates_a_duplicate(self, mock_request: MagicMock) -> None:
        """Opzoeken mislukt (limiet, quotum, storing): fout, geen nieuwe relatie (review 1 dec).

        Vroeger gaf een antwoord anders dan 200 "niet gevonden", en dan maakte push_relation een
        tweede debiteur aan plus een extra fout in de teller van de certificering.
        """
        for status, text in ((429, "Too many"), (403, "Out of call volume quota."), (500, "x")):
            mock_request.reset_mock()
            mock_request.return_value = MagicMock(status_code=status, json=lambda: {}, text=text)
            with self.subTest(status=status), self.assertRaises(AccountingSyncError):
                push_relation(
                    self.config,
                    cast(dict[str, Any], make_recipient_snapshot(email="klant@example.com")),
                )
            methods = [c.args[0] for c in mock_request.call_args_list]
            self.assertNotIn("POST", methods)

    @patch("orders.services.providers.snelstart.requests.request")
    def test_empty_email_raises(self, mock_request: MagicMock) -> None:
        """Leeg email -> expliciete fout, geen stille None en geen request."""
        with self.assertRaises(AccountingSyncError):
            push_relation(
                self.config,
                cast(
                    dict[str, Any],
                    make_recipient_snapshot(email="", person="Geen Mail"),
                ),
            )
        mock_request.assert_not_called()


class RelationTenantIsolationTests(MadeFlowTestCase):
    """Twee tenants mogen elkaars relaties niet zien — config is per-tenant gescoped."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        future = int(time.time()) + 100_000
        self.config_a = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "primary_key": "pk-A",
                "client_key": "ck-A",
                "bearer_token": "bt-A",
                "bearer_token_expires_at": future,
            },
        )
        self.tenant_b = Tenant.objects.create(name="Bakkerij B", slug="bakkerij-b", domain="")
        self.config_b = AccountingConfig.objects.create(
            tenant=self.tenant_b,
            provider="snelstart",
            is_active=True,
            credentials={
                "primary_key": "pk-B",
                "client_key": "ck-B",
                "bearer_token": "bt-B",
                "bearer_token_expires_at": future,
            },
        )

    @patch("orders.services.providers.snelstart.requests.request")
    def test_each_config_uses_own_subscription_key(self, mock_request: MagicMock) -> None:
        """Elke lookup gaat met de subscription-key van de eigen tenant-config."""
        mock_request.return_value = MagicMock(status_code=200, json=lambda: [])

        _find_relation_by_email(self.config_a, "klant@example.com")
        headers_a = mock_request.call_args.kwargs["headers"]
        self.assertEqual(headers_a["Ocp-Apim-Subscription-Key"], "pk-A")

        _find_relation_by_email(self.config_b, "klant@example.com")
        headers_b = mock_request.call_args.kwargs["headers"]
        self.assertEqual(headers_b["Ocp-Apim-Subscription-Key"], "pk-B")

    @patch("orders.services.providers.snelstart.requests.request")
    def test_tenant_b_does_not_see_tenant_a_relation(self, mock_request: MagicMock) -> None:
        """Tenant B's API-respons (leeg) bepaalt B's resultaat, niet A's relatie."""

        def fake_request(method: str, url: str, **kwargs: object) -> MagicMock:
            key = kwargs["headers"]["Ocp-Apim-Subscription-Key"]  # type: ignore[index]
            if key == "pk-A":
                return MagicMock(
                    status_code=200,
                    json=lambda: [{"id": "rel-A", "email": "klant@example.com"}],
                )
            return MagicMock(status_code=200, json=lambda: [])

        mock_request.side_effect = fake_request

        self.assertEqual(_find_relation_by_email(self.config_a, "klant@example.com"), "rel-A")
        self.assertIsNone(_find_relation_by_email(self.config_b, "klant@example.com"))


class PushDailyRevenueTests(SnelStartTestBase):
    """Dagomzet: grootboek-mapping per categorie (hard-fail) + BTW uit cache."""

    def setUp(self) -> None:
        super().setUp()
        # ledger_accounts_mapping: ledger_category -> SnelStart grootboek-id.
        self.config.credentials["ledger_accounts_mapping"] = {
            "8000": "gb-laag",
            "8010": "gb-hoog",
        }
        self.config.save(update_fields=["credentials"])
        self.daily_export = {
            "date": "2026-03-31",
            "description": "Dagomzet MadeFlow 2026-03-31",
            "category_breakdown": [
                {
                    "ledger_category": "8000",
                    "category_name": "Brood",
                    "excl_vat": "100.00",
                    "tax": "9.00",
                },
                {
                    "ledger_category": "8010",
                    "category_name": "Taart",
                    "excl_vat": "100.00",
                    "tax": "21.00",
                },
            ],
        }

    @patch("orders.services.providers.snelstart.requests.request")
    def test_grootboek_en_btw_per_regel(self, mock_request: MagicMock) -> None:
        """Elke boekingsregel krijgt grootboekId uit de mapping + btwSoort uit de cache."""
        mock_request.return_value = MagicMock(status_code=201, json=lambda: {"id": "do-1"})
        ext_id = push_daily_revenue(self.config, self.daily_export)
        self.assertEqual(ext_id, "do-1")

        payload = mock_request.call_args.kwargs.get("json") or mock_request.call_args[1].get("json")
        regels = payload["boekingsregels"]
        self.assertEqual(len(regels), 2)
        self.assertEqual(regels[0]["grootboekId"], "gb-laag")
        self.assertEqual(regels[0]["btwSoort"], "Laag")  # 9% uit tax_rates_cache
        self.assertAlmostEqual(regels[0]["bedrag"], 109.0)
        self.assertEqual(regels[1]["grootboekId"], "gb-hoog")
        self.assertEqual(regels[1]["btwSoort"], "Hoog")  # 21% uit tax_rates_cache

    @patch("orders.services.providers.snelstart.requests.request")
    def test_missing_mapping_hard_fail(self, mock_request: MagicMock) -> None:
        """Categorie zonder mapping -> AccountingSyncError met de categorie-naam, geen push."""
        self.config.credentials["ledger_accounts_mapping"] = {"8000": "gb-laag"}  # 8010 ontbreekt
        self.config.save(update_fields=["credentials"])
        with self.assertRaises(AccountingSyncError) as ctx:
            push_daily_revenue(self.config, self.daily_export)
        self.assertIn("Taart", str(ctx.exception))
        mock_request.assert_not_called()

    @patch("orders.services.providers.snelstart.requests.request")
    def test_btw_uit_cache_niet_heuristiek(self, mock_request: MagicMock) -> None:
        """Regressie: btwSoort komt uit tax_rates_cache (namen), niet uit de oude 1/2/0-heuristiek."""
        mock_request.return_value = MagicMock(status_code=201, json=lambda: {"id": "do-2"})
        push_daily_revenue(self.config, self.daily_export)
        payload = mock_request.call_args.kwargs.get("json") or mock_request.call_args[1].get("json")
        soorten = {r["btwSoort"] for r in payload["boekingsregels"]}
        self.assertEqual(soorten, {"Laag", "Hoog"})
        self.assertNotIn("1", soorten)
        self.assertNotIn("2", soorten)

    @patch("orders.services.providers.snelstart.requests.request")
    def test_zero_amount_category(self, mock_request: MagicMock) -> None:
        """Categorie met excl_vat 0 -> rate 0 -> btwSoort 'Geen', grootboekId blijft gezet."""
        export = {
            "date": "2026-03-31",
            "description": "Dagomzet",
            "category_breakdown": [
                {
                    "ledger_category": "8000",
                    "category_name": "Statiegeld",
                    "excl_vat": "0.00",
                    "tax": "0.00",
                },
            ],
        }
        mock_request.return_value = MagicMock(status_code=201, json=lambda: {"id": "do-0"})
        push_daily_revenue(self.config, export)
        payload = mock_request.call_args.kwargs.get("json") or mock_request.call_args[1].get("json")
        regel = payload["boekingsregels"][0]
        self.assertEqual(regel["bedrag"], 0)
        self.assertEqual(regel["grootboekId"], "gb-laag")
        self.assertEqual(regel["btwSoort"], "Geen")


class TestConnectionEchoTests(SnelStartTestBase):
    """De verbindingstest roept ``/echo/{input}`` aan; ``/echo`` kale geeft 404 (1 dec 2026)."""

    def test_echo_met_invoer(self) -> None:
        from orders.services.providers.snelstart import test_connection

        with patch(
            "orders.services.providers.snelstart._request_with_retry",
            return_value=MagicMock(status_code=200),
        ) as req:
            self.assertTrue(test_connection(self.config))
        self.assertTrue(req.call_args.args[1].endswith("/echo/madeflow"))
