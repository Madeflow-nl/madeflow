"""Service: de boekhouder koppelt het pakket met zijn code (PLAN_BOEKHOUDWIZARD V6c).

De schermen staan in ``tests_views_setup_wizard_accountant_connect``; hier de regels zelf.
"""

from __future__ import annotations

from typing import Any
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.core.cache import cache
from django.test import RequestFactory, override_settings

from core.models import ActivityLog
from core.services.oauth_guest import park_guest_callback
from core.services.oauth_state import consume_oauth_state_record
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.services.providers.exact_client import APPROVAL_PENDING
from orders.services.providers.registry import provider_for
from orders.services.setup_wizard import accountant_connect as connect
from orders.services.setup_wizard import invite as inv
from orders.services.setup_wizard.contract import STEP_MONEY, STEP_REVENUE_VAT

CONFIGURED = {
    "EXACT_CLIENT_ID": "exact-client",
    "EXACT_REDIRECT_URI": "https://madeflow.nl/oauth/callback/exact/",
}
_VIEWS = "orders.views.accounting_oauth"


def _connected(config: AccountingConfig, token_data: Any, **_kwargs: Any) -> bool:
    """Wat ``connect_exact`` doet bij één bekende administratie, zonder Exact."""
    config.credentials = {"division": "123", "division_bound": "123", "division_name": "Proef"}
    config.is_active = True
    return True


@override_settings(**CONFIGURED)
class AccountantConnectServiceTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="exact", answers={})
        self.issued = inv.create_invite(
            tenant=self.tenant,
            email="boekhouder@example.com",
            steps=[STEP_REVENUE_VAT, STEP_MONEY],
            actor=self.user,
            may_connect=True,
        )
        self.invite = self.issued.invite

    def _parked(self) -> tuple[str, str]:
        """Start en de terugkeer van het pakket: geeft cookie en parkeersleutel."""
        url, cookie = connect.start(self.tenant, self.invite, self.issued.raw_token)
        state = parse_qs(urlparse(url).query)["state"][0]
        record = consume_oauth_state_record(state)
        assert record is not None
        key = park_guest_callback(record, "exact-code")
        assert key is not None
        return cookie, key

    def _finish(self, cookie: str, key: str) -> Any:
        with (
            mock.patch(f"{_VIEWS}.exchange_exact_code", return_value={"access_token": "a"}),
            mock.patch(f"{_VIEWS}.connect_exact", side_effect=_connected),
            mock.patch("orders.services.providers.exact_rights.check_rights_after_connect"),
        ):
            return connect.finish(self.tenant, cookie, key, RequestFactory().get("/"))

    def test_start_bindt_aan_code_en_browser(self) -> None:
        url, cookie = connect.start(self.tenant, self.invite, self.issued.raw_token)
        self.assertTrue(url.startswith("https://start.exactonline.nl/"))
        token, _sep, secret = cookie.partition(":")
        self.assertEqual(token, self.issued.raw_token)
        self.assertGreater(len(secret), 30)
        self.assertNotIn(secret, url)

    def test_afronden_koppelt_op_slot(self) -> None:
        self.assertEqual(self._finish(*self._parked()).raw_token, self.issued.raw_token)
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertTrue(config.approval_pending and config.is_active)
        self.assertEqual(provider_for(config).setup_missing(config)[0], APPROVAL_PENDING)
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="accountant_connected").exists()
        )

    def test_andere_browserwaarde_weigert(self) -> None:
        cookie, key = self._parked()
        with self.assertRaisesMessage(connect.ConnectRefused, connect.FAILED):
            self._finish(cookie.split(":")[0] + ":anders", key)
        self.assertFalse(AccountingConfig.objects.filter(tenant=self.tenant).exists())

    def test_ingetrokken_tijdens_het_koppelen(self) -> None:
        cookie, key = self._parked()
        inv.revoke_invites(tenant=self.tenant, actor=self.user)
        with self.assertRaisesMessage(connect.ConnectRefused, connect.DEAD):
            self._finish(cookie, key)
        self.assertFalse(AccountingConfig.objects.filter(tenant=self.tenant).exists())

    def test_eigenaar_koppelde_intussen_zelf(self) -> None:
        cookie, key = self._parked()
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={"division": "9"}
        )
        with self.assertRaisesMessage(connect.ConnectRefused, connect.TAKEN):
            self._finish(cookie, key)
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertEqual((config.credentials, config.approval_pending), ({"division": "9"}, False))

    def test_mislukt_koppelen_laat_niets_achter(self) -> None:
        cookie, key = self._parked()
        with (
            mock.patch(f"{_VIEWS}.exchange_exact_code", side_effect=RuntimeError("weg")),
            self.assertRaisesMessage(connect.ConnectRefused, connect.FAILED),
        ):
            connect.finish(self.tenant, cookie, key, RequestFactory().get("/"))
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertFalse(config.approval_pending or config.is_active)

    def test_koppelen_buiten_een_transactie(self) -> None:
        """Koude blik 4 dec, 1: de tokenketen gebruikt een eigen verbinding en zou anders wachten."""
        from django.db import connection

        depth = len(connection.savepoint_ids)
        seen: list[int] = []

        def watch(config: AccountingConfig, token_data: Any, **kwargs: Any) -> bool:
            seen.append(len(connection.savepoint_ids))
            return _connected(config, token_data, **kwargs)

        cookie, key = self._parked()
        with (
            mock.patch(f"{_VIEWS}.exchange_exact_code", return_value={"access_token": "a"}),
            mock.patch(f"{_VIEWS}.connect_exact", side_effect=watch),
            mock.patch("orders.services.providers.exact_rights.check_rights_after_connect"),
        ):
            connect.finish(self.tenant, cookie, key, RequestFactory().get("/"))
        self.assertEqual(seen, [depth])

    def test_mislukt_na_de_tokens_ruimt_sleutels_en_slot_op(self) -> None:
        def half(config: AccountingConfig, token_data: Any, **_kw: Any) -> bool:
            config.credentials = {"access_token": "x", "divisions": []}
            config.save()
            raise RuntimeError("403 op system/Divisions")

        cookie, key = self._parked()
        with (
            mock.patch(f"{_VIEWS}.exchange_exact_code", return_value={"access_token": "a"}),
            mock.patch(f"{_VIEWS}.connect_exact", side_effect=half),
            self.assertRaisesMessage(connect.ConnectRefused, connect.FAILED),
        ):
            connect.finish(self.tenant, cookie, key, RequestFactory().get("/"))
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertFalse(config.approval_pending or config.is_active)
        self.assertNotIn("access_token", config.credentials)

    def test_opruimen_raakt_alleen_een_koppeling_op_slot(self) -> None:
        from orders.services.accounting_disconnect import release_failed_coupling

        own = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={"access_token": "x"}
        )
        release_failed_coupling(own)
        own.refresh_from_db()
        self.assertTrue(own.is_active)
        AccountingConfig.objects.filter(pk=own.pk).update(approval_pending=True)
        release_failed_coupling(own)
        own.refresh_from_db()
        self.assertFalse(own.is_active or own.approval_pending)
        self.assertNotIn("access_token", own.credentials)

    def test_eerder_verstuurd_met_het_nieuwe_pakket_dan_de_eigenaar(self) -> None:
        """Koude blik 4 dec, 5: de oude rij is van een ander pakket, maar Exact boekte al eens."""
        AccountingConfig.objects.create(tenant=self.tenant, provider="snelstart", credentials={})
        with mock.patch(
            f"{connect.__name__}.last_place",
            side_effect=lambda tenant_id, provider: ("1", "70") if provider == "exact" else None,
        ):
            self.assertEqual(connect.refusal(self.tenant, self.invite), connect.OWNER_CONNECTS)

    def test_na_een_verzendpoging_alleen_de_eigenaar(self) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", approval_pending=True, credentials={}
        )
        with mock.patch(f"{connect.__name__}.last_place", return_value=("123", "70")):
            self.assertEqual(connect.refusal(self.tenant, self.invite), connect.OWNER_CONNECTS)

    def test_eigen_onbevestigde_koppeling_mag_hij_overdoen(self) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", approval_pending=True, credentials={}
        )
        self.assertEqual(connect.refusal(self.tenant, self.invite), "")

    def test_halve_koppeling_van_de_eigenaar_blijft_van_hem(self) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", credentials={"access_token": "x"}
        )
        self.assertEqual(connect.refusal(self.tenant, self.invite), connect.TAKEN)

    def test_uitnodiging_zonder_koppelen(self) -> None:
        self.invite.may_connect = False
        self.assertNotEqual(connect.refusal(self.tenant, self.invite), "")
        with self.assertRaises(connect.ConnectRefused):
            connect.start(self.tenant, self.invite, self.issued.raw_token)


_OFFICE = [
    {"code": "111", "name": "Bakkerij Proef"},
    {"code": "222", "name": "Andere klant van het kantoor"},
]


def _must_choose(config: AccountingConfig, token_data: Any, **_kwargs: Any) -> bool:
    """Wat ``connect_exact`` doet bij een login met meer administraties."""
    config.credentials = {"divisions": list(_OFFICE), "division": ""}
    config.is_active = False
    return False


@override_settings(**CONFIGURED)
class AccountantChoiceServiceTests(AccountantConnectServiceTests):
    """V6d: de lijst van het kantoor staat alleen in de cache, onder de browser die koppelde."""

    def _finish(self, cookie: str, key: str) -> Any:
        with (
            mock.patch(f"{_VIEWS}.exchange_exact_code", return_value={"access_token": "a"}),
            mock.patch(f"{_VIEWS}.connect_exact", side_effect=_must_choose),
        ):
            return connect.finish(self.tenant, cookie, key, RequestFactory().get("/"))

    def _choose(self, cookie: str, code: str) -> None:
        with (
            mock.patch(f"{_VIEWS}.load_exact_ledgers"),
            mock.patch("orders.services.providers.exact_rights.check_rights_after_connect"),
        ):
            connect.choose(self.tenant, self.invite, cookie, code, RequestFactory().post("/"))

    def test_afronden_koppelt_op_slot(self) -> None:
        cookie, key = self._parked()
        done = self._finish(cookie, key)
        self.assertTrue(done.must_choose)
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertTrue(config.approval_pending)
        self.assertNotIn("divisions", config.credentials)
        self.assertNotIn("Andere klant", str(config.credentials))
        self.assertEqual(connect.pending_choices(self.invite, cookie), _OFFICE)

    def test_andere_browser_ziet_de_lijst_niet(self) -> None:
        cookie, key = self._parked()
        self._finish(cookie, key)
        token = cookie.split(":")[0]
        self.assertEqual(connect.pending_choices(self.invite, f"{token}:anders"), [])
        self.assertEqual(connect.pending_choices(self.invite, ""), [])
        with self.assertRaisesMessage(connect.ConnectRefused, connect.EXPIRED):
            self._choose(f"{token}:anders", "111")

    def test_kiezen_bewaart_alleen_de_keuze(self) -> None:
        cookie, key = self._parked()
        self._finish(cookie, key)
        self._choose(cookie, "111")
        config = AccountingConfig.objects.get(tenant=self.tenant)
        creds = config.credentials
        self.assertEqual((creds["division"], creds["division_name"]), ("111", "Bakkerij Proef"))
        self.assertNotIn("Andere klant", str(creds))
        self.assertTrue(config.approval_pending and config.is_active)
        self.assertEqual(provider_for(config).setup_missing(config)[0], APPROVAL_PENDING)
        self.assertEqual(connect.pending_choices(self.invite, cookie), [])

    def test_alleen_een_code_uit_de_lijst(self) -> None:
        cookie, key = self._parked()
        self._finish(cookie, key)
        with self.assertRaises(connect.ConnectRefused):
            self._choose(cookie, "999")
        self.assertFalse(AccountingConfig.objects.get(tenant=self.tenant).is_active)

    def test_kiezen_na_intrekken_kan_niet(self) -> None:
        cookie, key = self._parked()
        self._finish(cookie, key)
        inv.revoke_invites(tenant=self.tenant, actor=self.user)
        with self.assertRaisesMessage(connect.ConnectRefused, connect.DEAD):
            self._choose(cookie, "111")

    def test_lijst_verloopt(self) -> None:
        cookie, key = self._parked()
        self._finish(cookie, key)
        cache.clear()
        with self.assertRaisesMessage(connect.ConnectRefused, connect.EXPIRED):
            self._choose(cookie, "111")


class InviteMayConnectTests(TwoTenantTestCase):
    def test_alleen_bij_een_pakket_dat_het_kan(self) -> None:
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="moneybird", answers={})
        with self.assertRaises(inv.InviteRefused):
            inv.create_invite(
                tenant=self.tenant,
                email="b@example.com",
                steps=[STEP_MONEY],
                actor=self.user,
                may_connect=True,
            )

    def test_zonder_koppelen_en_zonder_koppeling_geweigerd(self) -> None:
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="exact", answers={})
        with self.assertRaises(inv.InviteRefused):
            inv.create_invite(
                tenant=self.tenant, email="b@example.com", steps=[STEP_MONEY], actor=self.user
            )

    def test_na_een_verzending_geen_code_om_te_koppelen(self) -> None:
        """Proef op test 4 dec: ontkoppeld na eerdere boekingen, toch ging er een code uit."""
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="exact", answers={})
        AccountingConfig.objects.create(tenant=self.tenant, provider="exact", credentials={})
        with (
            mock.patch(f"{inv.__name__}.last_place", return_value=("123", "70")),
            self.assertRaises(inv.InviteRefused),
        ):
            inv.create_invite(
                tenant=self.tenant,
                email="b@example.com",
                steps=[STEP_MONEY],
                actor=self.user,
                may_connect=True,
            )
