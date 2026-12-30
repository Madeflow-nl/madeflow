"""Tokenketen Exact Online: verversen op het juiste moment, gedeeld tussen zaken, fail-closed."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests
from django.conf import settings
from django.db import connections, transaction
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.exceptions import AccountingSyncError
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingConfig, ExactTokenChain
from orders.services import exact_token_chain
from orders.services.accounting_credentials import get_secret
from orders.services.accounting_oauth import get_valid_token
from orders.services.exact_token_chain import (
    TOKEN_DB,
    keep_alive,
    release,
    store_from_authorization,
    token_for,
)
from orders.tests_exact_fixtures import (
    JOURNALS,
    FakeResponse,
    attach_token_chain,
    rows_as_list,
    token_not_expired,
)

_POST = "orders.services.exact_token_chain.requests.post"
_REQ = "orders.services.providers.exact_client.requests.request"


def _new_pair() -> FakeResponse:
    return FakeResponse(
        200, {"access_token": "nieuw-token", "refresh_token": "nieuw-refresh", "expires_in": 600}
    )


def _age(chain: ExactTokenChain, seconds: int) -> None:
    chain.obtained_at = timezone.now() - timedelta(seconds=seconds)
    chain.save(update_fields=["obtained_at"])


class TokenForTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True
        )
        self.chain = attach_token_chain(self.config)

    @patch(_POST)
    def test_jonger_dan_570_seconden_wordt_niet_ververst(self, post: MagicMock) -> None:
        _age(self.chain, 569)
        self.assertEqual(token_for(self.config), "nep-token")
        post.assert_not_called()

    @patch(_POST)
    def test_vanaf_570_seconden_ververst_en_slaat_nieuw_paar_op(self, post: MagicMock) -> None:
        _age(self.chain, 570)
        post.return_value = _new_pair()
        self.assertEqual(token_for(self.config), "nieuw-token")
        self.chain.refresh_from_db()
        self.assertEqual(get_secret(self.chain.tokens, "refresh_token"), "nieuw-refresh")
        self.assertEqual(post.call_args.kwargs["data"]["refresh_token"], "nep-refresh")
        post.reset_mock()
        self.assertEqual(token_for(self.config), "nieuw-token")
        post.assert_not_called()

    @patch(_POST)
    def test_not_expired_is_geen_verbroken_koppeling(self, post: MagicMock) -> None:
        _age(self.chain, 600)
        post.return_value = token_not_expired()
        self.assertEqual(token_for(self.config), "nep-token")
        self.config.refresh_from_db()
        self.assertEqual(self.config.last_error, "")
        self.assertTrue(self.config.is_active)

    @patch(_POST)
    def test_ongeldige_refresh_token_vraagt_opnieuw_koppelen(self, post: MagicMock) -> None:
        _age(self.chain, 600)
        post.return_value = FakeResponse(400, {"error": "invalid_grant"}, {})
        with self.assertRaises(AccountingSyncError):
            token_for(self.config)
        self.config.refresh_from_db()
        self.assertIn("koppel opnieuw", self.config.last_error)

    @patch(_POST)
    def test_netwerkfout_laat_het_oude_paar_staan(self, post: MagicMock) -> None:
        _age(self.chain, 600)
        post.side_effect = requests.ConnectionError()
        with self.assertRaises(AccountingSyncError):
            token_for(self.config)
        self.chain.refresh_from_db()
        self.assertEqual(get_secret(self.chain.tokens, "refresh_token"), "nep-refresh")
        self.config.refresh_from_db()
        self.assertEqual(self.config.last_error, "")

    def test_tokens_staan_versleuteld_in_de_database(self) -> None:
        self.assertTrue(str(self.chain.tokens["access_token"]).startswith("enc::"))
        self.assertNotIn("nep-token", str(self.chain.tokens))

    def test_zonder_keten_geen_aanroep_maar_opnieuw_koppelen(self) -> None:
        release(self.config)
        with patch(_POST) as post, self.assertRaises(AccountingSyncError):
            token_for(self.config)
        post.assert_not_called()

    def test_ontkoppelen_in_de_backoffice_ruimt_de_keten_op(self) -> None:
        resp = self.client.post(reverse("orders:accounting_disconnect"))
        self.assertEqual(resp.status_code, 200)
        self.config.refresh_from_db()
        self.assertIsNone(self.config.exact_token_chain)
        self.assertEqual(ExactTokenChain.objects.count(), 0)

    def test_bestaande_tokenfunctie_stuurt_exact_naar_de_keten(self) -> None:
        self.assertEqual(get_valid_token(self.config), "nep-token")

    def test_onvolledige_autorisatie_wordt_geweigerd(self) -> None:
        with self.assertRaises(AccountingSyncError):
            store_from_authorization(self.config, "token", "refresh", "")


class EigenTransactieTests(FrozenTimeMixin, MadeFlowTestCase):
    """Bevinding 9 (koude blik 21 nov): verversen binnen een andere transactie mag het nieuwe
    paar niet verliezen als die transactie terugrolt; Exact heeft het oude dan al ingetrokken."""

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True
        )
        self.chain = attach_token_chain(self.config)

    def test_tokenverbinding_wijst_naar_dezelfde_database(self) -> None:
        from bakery_backoffice.settings.base import with_token_alias

        default = {"ENGINE": "django.db.backends.postgresql", "NAME": "madeflow"}
        databases = with_token_alias({"default": default})
        self.assertEqual(databases[TOKEN_DB], default)
        self.assertIsNot(databases[TOKEN_DB], default)
        self.assertIn(TOKEN_DB, settings.DATABASES)

    def test_buiten_tests_ververst_het_over_de_eigen_verbinding(self) -> None:
        with override_settings(EXACT_TOKENS_ON_DEFAULT=False):
            self.assertEqual(exact_token_chain._token_db(), TOKEN_DB)
        self.assertEqual(exact_token_chain._token_db(), "default")


class EchteTransactieTests(TransactionTestCase):
    """Met echte transacties en de echte tweede verbinding ``tokens`` naar de testdatabase."""

    databases = {"default", TOKEN_DB}

    def setUp(self) -> None:
        from core.models import Tenant

        self.assertEqual(
            connections[TOKEN_DB].settings_dict["NAME"],
            connections["default"].settings_dict["NAME"],
        )
        self.tenant = Tenant.objects.create(name="Proef", slug="proef-tokens")
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True
        )
        self.chain = attach_token_chain(self.config)
        _age(self.chain, 600)

    def tearDown(self) -> None:
        connections[TOKEN_DB].close()

    @patch(_POST)
    def test_nieuw_paar_overleeft_een_teruggerolde_buitentransactie(self, post: MagicMock) -> None:
        post.return_value = _new_pair()

        class _Terug(Exception):
            pass

        with override_settings(EXACT_TOKENS_ON_DEFAULT=False):
            with self.assertRaises(_Terug), transaction.atomic():
                self.assertEqual(token_for(self.config), "nieuw-token")
                raise _Terug
        self.chain.refresh_from_db()
        self.assertEqual(get_secret(self.chain.tokens, "refresh_token"), "nieuw-refresh")

    @patch(_POST)
    def test_over_default_gaat_het_nieuwe_paar_verloren(self, post: MagicMock) -> None:
        """Tegenproef: zonder eigen verbinding rolt het nieuwe paar mee terug (de oude fout)."""
        post.return_value = _new_pair()

        class _Terug(Exception):
            pass

        with self.assertRaises(_Terug), transaction.atomic():
            token_for(self.config)
            raise _Terug
        self.chain.refresh_from_db()
        self.assertEqual(get_secret(self.chain.tokens, "refresh_token"), "nep-refresh")


class GedeeldeKetenTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config_a = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True
        )
        self.config_b = AccountingConfig.objects.create(
            tenant=self.other_tenant, provider="exact", is_active=True
        )

    @patch(_POST)
    def test_zelfde_exact_gebruiker_deelt_een_keten_en_overleeft_verversen(
        self, post: MagicMock
    ) -> None:
        attach_token_chain(self.config_a, "boekhouder-1")
        attach_token_chain(self.config_b, "boekhouder-1")
        self.assertEqual(self.config_a.exact_token_chain_id, self.config_b.exact_token_chain_id)
        self.assertEqual(ExactTokenChain.objects.count(), 1)
        assert self.config_a.exact_token_chain is not None
        _age(self.config_a.exact_token_chain, 600)
        post.return_value = _new_pair()
        self.assertEqual(token_for(self.config_a), "nieuw-token")
        self.assertEqual(token_for(self.config_b), "nieuw-token")
        self.assertEqual(post.call_count, 1)

    def test_andere_exact_gebruiker_heeft_een_eigen_keten(self) -> None:
        attach_token_chain(self.config_a, "boekhouder-1")
        store_from_authorization(self.config_b, "token-b", "refresh-b", "boekhouder-2")
        self.assertNotEqual(self.config_a.exact_token_chain_id, self.config_b.exact_token_chain_id)
        self.assertEqual(token_for(self.config_a), "nep-token")
        self.assertEqual(token_for(self.config_b), "token-b")

    def test_laatste_ontkoppeling_wist_de_tokens(self) -> None:
        attach_token_chain(self.config_a, "boekhouder-1")
        attach_token_chain(self.config_b, "boekhouder-1")
        release(self.config_a)
        self.assertEqual(ExactTokenChain.objects.count(), 1)
        self.assertEqual(token_for(self.config_b), "nep-token")
        release(self.config_b)
        self.assertEqual(ExactTokenChain.objects.count(), 0)


class LichteAanroepTests(FrozenTimeMixin, TwoTenantTestCase):
    """De nachtelijke aanroep die de refresh-token in leven houdt (ADR-0021)."""

    def setUp(self) -> None:
        super().setUp()
        self.config_a = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={"division": "1"}
        )
        self.config_b = AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="exact",
            is_active=True,
            credentials={"division": "2"},
        )

    @patch(_REQ)
    @patch(_POST)
    def test_een_aanroep_per_keten_en_die_ververst_het_paar(
        self, post: MagicMock, req: MagicMock
    ) -> None:
        store_from_authorization(self.config_a, "token", "refresh", "gebruiker-1")
        store_from_authorization(self.config_b, "token", "refresh", "gebruiker-1")
        _age(ExactTokenChain.objects.get(configs=self.config_a), 86_400)
        post.return_value = _new_pair()
        req.return_value = rows_as_list(JOURNALS[:1])
        self.assertEqual(keep_alive(), [])
        self.assertEqual((post.call_count, req.call_count), (1, 1))
        fresh = ExactTokenChain.objects.get(configs=self.config_a)
        self.assertEqual(get_secret(fresh.tokens, "refresh_token"), "nieuw-refresh")

    @patch(_REQ)
    def test_elke_keten_krijgt_zijn_eigen_aanroep(self, req: MagicMock) -> None:
        store_from_authorization(self.config_a, "token", "refresh", "gebruiker-1")
        store_from_authorization(self.config_b, "token", "refresh", "gebruiker-2")
        req.return_value = rows_as_list(JOURNALS[:1])
        self.assertEqual(keep_alive(), [])
        self.assertEqual(req.call_count, 2)
        self.assertEqual(keep_alive(self.tenant.slug), [])
        self.assertEqual(req.call_count, 3)

    @patch(_REQ)
    def test_mislukte_aanroep_gooit_niet_en_komt_terug_als_melding(self, req: MagicMock) -> None:
        store_from_authorization(self.config_a, "token", "refresh", "gebruiker-1")
        req.return_value = FakeResponse(403, {"error": {"message": {"value": "Forbidden"}}})
        failed = keep_alive()
        self.assertEqual([(f[0], f[1]) for f in failed], [(self.tenant.pk, self.tenant.slug)])
        self.assertIn("Forbidden", failed[0][2])

    @patch(_REQ)
    def test_zonder_keten_of_administratie_geen_aanroep(self, req: MagicMock) -> None:
        store_from_authorization(self.config_a, "token", "refresh", "gebruiker-1")
        self.config_a.credentials = {}
        self.config_a.save(update_fields=["credentials"])
        self.assertEqual(keep_alive(), [])
        req.assert_not_called()

    @patch("orders.services.accounting_list_report.send_report_and_stamp", return_value=True)
    @patch("orders.services.exact_token_chain.keep_alive")
    def test_de_nachtrun_zet_een_mislukte_aanroep_in_de_melding(
        self, alive: MagicMock, send: MagicMock
    ) -> None:
        from django.core.management import call_command

        alive.return_value = [(self.tenant.pk, self.tenant.slug, "De aanroep mislukte")]
        call_command("generate_daily_revenue", stdout=MagicMock(), stderr=MagicMock())
        reports = send.call_args.args[0]
        mine = next(r for r in reports if r.tenant_id == self.tenant.pk)
        self.assertIn("De aanroep mislukte", mine.lines)
