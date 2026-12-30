"""De melding "koppeling werkt niet meer" in de bel, voor elk pakket (3 dec 2026)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

import requests
from django.test import override_settings
from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from core.exceptions import AccountingConnectionError, AccountingSyncError
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingConfig, DailyRevenue, Invoice
from orders.services import accounting_connection_notice as notice
from orders.services import snelstart_coupling as sc
from orders.services.accounting_disconnect import disconnect
from orders.services.accounting_oauth import refresh_token
from orders.services.accounting_sync import sync_invoice
from orders.services.exact_token_chain import RECONNECT, store_from_authorization, token_for
from orders.services.providers import snelstart


def _answer(status: int, body: bytes = b"{}") -> requests.Response:
    resp = requests.Response()
    resp.status_code = status
    resp._content = body
    return resp


def _open(tenant: Any) -> list[Alert]:
    return list(Alert.objects.filter(tenant=tenant, alert_type=notice.ALERT_TYPE, is_read=False))


class NoticeTests(MadeFlowTestCase):
    def _config(self, provider: str, **credentials: Any) -> AccountingConfig:
        return AccountingConfig.objects.create(
            tenant=self.tenant, provider=provider, is_active=True, credentials=credentials
        )

    def test_report_broken_says_why_and_what_to_do_once(self) -> None:
        config = self._config("snelstart")
        notice.report_broken(config, notice.KEY_NOT_ACCEPTED)
        notice.report_broken(config, notice.KEY_NOT_ACCEPTED)
        (alert,) = _open(self.tenant)
        self.assertEqual(alert.title, "SnelStart werkt niet meer: koppel opnieuw")
        self.assertIn(notice.KEY_NOT_ACCEPTED, alert.message)
        self.assertIn("Ontkoppel niet eerst", alert.message)
        self.assertIn("boekhouding", alert.link)
        self.assertFalse(AlertService.is_dismissible(alert.alert_type))
        self.assertEqual(notice.close_broken(self.tenant), 1)
        notice.report_broken(config, notice.KEY_NOT_ACCEPTED)
        self.assertEqual(len(_open(self.tenant)), 1)

    def test_not_for_a_coupling_that_is_not_on(self) -> None:
        config = self._config("snelstart")
        config.is_active = False
        notice.report_broken(config, notice.KEY_NOT_ACCEPTED)
        self.assertEqual(_open(self.tenant), [])

    def test_snelstart_refused_key_opens_and_a_token_closes(self) -> None:
        config = self._config("snelstart", client_key="ck")
        path = "orders.services.providers.snelstart.requests.request"
        with patch(path, return_value=_answer(503)), self.assertRaises(AccountingSyncError):
            snelstart._fetch_bearer_token(config)
        self.assertEqual(_open(self.tenant), [])
        with (
            patch(path, return_value=_answer(400)),
            self.assertRaisesMessage(AccountingSyncError, snelstart.KEY_REFUSED),
        ):
            snelstart._fetch_bearer_token(config)
        self.assertEqual(len(_open(self.tenant)), 1)
        with patch(path, return_value=_answer(200, b'{"access_token": "t", "expires_in": 3599}')):
            snelstart._fetch_bearer_token(config)
        self.assertEqual(_open(self.tenant), [])

    def test_snelstart_removed_in_the_package_opens(self) -> None:
        self._config("snelstart", **{sc.COUPLED_KEY: "n" * 43})
        payload = {"ActionType": "Delete", "ReferenceKey": f"{self.tenant.pk}.{'n' * 43}"}
        self.assertEqual(sc.handle_webhook(payload).code, "disconnected")
        (alert,) = _open(self.tenant)
        self.assertIn(notice.REMOVED_IN_PACKAGE, alert.message)

    @override_settings(SNELSTART_PRIMARY_KEY="pk")
    def test_snelstart_reconnect_closes(self) -> None:
        config = self._config("snelstart")
        notice.report_broken(config, notice.KEY_NOT_ACCEPTED)
        meta = {"administrations": [{"id": "a"}], "tax_rates": [], "ledger_accounts": []}
        fetch = "orders.services.accounting_snelstart_setup.fetch_metadata"
        with patch(fetch, return_value=meta):
            sc.connect_with_key(config, "nieuw")
        self.assertEqual(_open(self.tenant), [])

    def test_moneybird_expired_login_opens_and_a_token_closes(self) -> None:
        config = self._config("moneybird", refresh_token="rt", expires_at=0)
        path = "orders.services.accounting_oauth.requests.post"
        with patch(path, return_value=_answer(503)), self.assertRaises(AccountingSyncError):
            refresh_token(config)
        self.assertEqual(_open(self.tenant), [])
        with patch(path, return_value=_answer(401)), self.assertRaises(AccountingSyncError):
            refresh_token(config)
        (alert,) = _open(self.tenant)
        self.assertTrue(alert.title.startswith("Moneybird"))
        with patch(path, return_value=_answer(200, b'{"access_token": "t"}')):
            refresh_token(config)
        self.assertEqual(_open(self.tenant), [])

    def test_disconnect_closes(self) -> None:
        config = self._config("moneybird", access_token="x")
        notice.report_broken(config, notice.LOGIN_EXPIRED)
        disconnect(self.tenant, None)
        self.assertEqual(_open(self.tenant), [])


class AttemptTests(MadeFlowTestCase):
    """Een dode sleutel of login maakt van een wachtend record nooit "definitief mislukt"."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        today = timezone.localdate()
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="T-1",
            invoice_date=today,
            due_date=today,
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )

    def _nights(self, path: str, status: int, nights: int = 6) -> None:
        for _ in range(nights):
            with patch(path, return_value=_answer(status)) as call:
                sync_invoice(self.invoice)
            call.assert_called()
        self.invoice.refresh_from_db()

    def _moneybird(self) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"refresh_token": "rt", "expires_at": 0, "administration_id": "1"},
        )

    def test_moneybird_refused_login_does_not_count(self) -> None:
        self._moneybird()
        self._nights("orders.services.accounting_oauth.requests.post", 401)
        self.assertEqual(self.invoice.accounting_sync_status, "failed")
        self.assertEqual(self.invoice.accounting_sync_attempts, 0)

    def test_moneybird_outage_still_counts(self) -> None:
        self._moneybird()
        self._nights("orders.services.accounting_oauth.requests.post", 503, 5)
        self.assertEqual(self.invoice.accounting_sync_status, "failed_permanent")

    @patch(
        "orders.services.providers.snelstart_provider.SnelStartProvider.setup_missing",
        return_value=[],
    )
    def test_snelstart_refused_key_does_not_count(self, _setup: Any) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={"primary_key": "pk", "client_key": "ck"},
        )
        # De testfactuur heeft geen regels; het opzoeken en de tokenaanvraag zijn de echte code.
        build = "orders.services.providers.snelstart_invoices.build_sales_booking"
        with patch(build, return_value={"factuurnummer": "T-1"}):
            self._nights("orders.services.providers.snelstart.requests.request", 400)
        self.assertEqual(self.invoice.accounting_sync_status, "failed")
        self.assertEqual(self.invoice.accounting_sync_attempts, 0)

    def test_payment_registration_and_day_follow_the_same_rule(self) -> None:
        day = DailyRevenue.objects.create(tenant=self.tenant, date=timezone.localdate())
        for record in (self.invoice, day):
            for _ in range(6):
                record.mark_payment_failed(count=False)
                record.mark_sync_failed(count=False)
            self.assertEqual(record.accounting_payment_status, "failed")
            self.assertEqual(record.accounting_sync_status, "failed")
            for _ in range(5):
                record.mark_payment_failed()
            self.assertEqual(record.accounting_payment_status, "failed_permanent")

    def test_counts_as_attempt_sees_a_wrapped_refusal(self) -> None:
        self.assertTrue(notice.counts_as_attempt(AccountingSyncError("btw onbekend")))
        self.assertFalse(notice.counts_as_attempt(AccountingConnectionError("verlopen")))
        wrapped = AccountingSyncError("boeken mislukt")
        wrapped.__cause__ = AccountingConnectionError("verlopen")
        self.assertFalse(notice.counts_as_attempt(wrapped))


class ExactNoticeTests(TwoTenantTestCase):
    def test_expired_login_opens_and_one_login_closes_for_the_shared_chain(self) -> None:
        configs = [
            AccountingConfig.objects.create(tenant=t, provider="exact", is_active=True)
            for t in (self.tenant, self.other_tenant)
        ]
        for config in configs:
            store_from_authorization(config, "a", "r", "boekhouder-1")
        chain = configs[0].exact_token_chain
        assert chain is not None
        chain.tokens = {}
        chain.save(update_fields=["tokens"])
        for config in configs:
            with self.assertRaises(AccountingConnectionError):
                token_for(config)
            config.refresh_from_db()
            self.assertEqual(config.last_error, RECONNECT)
            self.assertEqual(len(_open(config.tenant)), 1)
        store_from_authorization(configs[0], "b", "r2", "boekhouder-1")
        for config in configs:
            config.refresh_from_db()
            self.assertEqual(config.last_error, "")
            self.assertEqual(_open(config.tenant), [])
