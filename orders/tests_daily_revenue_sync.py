"""Tests for dagomzet sync dispatcher + provider implementaties."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest import skipIf
from unittest.mock import MagicMock, patch

import requests

from alerts.models import Alert
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingSyncLog, DailyRevenue
from orders.services.accounting_sync import sync_daily_revenue

# SnelStart-flow is WIP; deze tests wachten op het SnelStart B2B-partnerantwoord.
# Tracker 370810d2-3115-8177. Zet _SNELSTART_WIP op False en werk de tests bij
# zodra de SnelStart bearer-flow af is.
_SNELSTART_WIP = True
_SNELSTART_WIP_REASON = "Boekhouding-tab/SnelStart-flow WIP, wacht op SnelStart (tracker 370810d2)"


class SyncDailyRevenueDispatcherTests(MadeFlowTestCase):
    """Tests for sync_daily_revenue() dispatch logic."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={"primary_key": "test", "client_key": "test"},
        )
        self.dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            order_count=5,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            category_breakdown=[
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "100.00",
                    "tax": "9.00",
                },
            ],
            vat_breakdown=[{"rate": "0.0900", "base": "100.00", "amount": "9.00"}],
            payment_breakdown=[{"method": "mollie", "amount": "109.00"}],
        )

    @skipIf(_SNELSTART_WIP, _SNELSTART_WIP_REASON)
    @patch("orders.services.providers.snelstart.push_daily_revenue")
    def test_sync_dispatches_to_provider(self, mock_push: MagicMock) -> None:
        mock_push.return_value = "ext-dr-123"
        sync_daily_revenue(self.dr)
        self.dr.refresh_from_db()
        assert self.dr.accounting_sync_status == "synced"
        assert self.dr.accounting_external_id == "ext-dr-123"
        mock_push.assert_called_once()

    @skipIf(_SNELSTART_WIP, _SNELSTART_WIP_REASON)
    @patch("orders.services.providers.snelstart.push_daily_revenue")
    def test_sync_creates_log(self, mock_push: MagicMock) -> None:
        mock_push.return_value = "ext-dr-123"
        sync_daily_revenue(self.dr)
        log = AccountingSyncLog.objects.get(daily_revenue=self.dr)
        assert log.record_type == "daily_revenue"
        assert log.status == "synced"
        assert log.provider == "snelstart"

    def test_skip_when_tenant_disabled(self) -> None:
        self.tenant.accounting_enabled = False
        self.tenant.save(update_fields=["accounting_enabled"])
        sync_daily_revenue(self.dr)
        self.dr.refresh_from_db()
        assert self.dr.accounting_sync_status == "pending"

    def test_skip_when_config_inactive(self) -> None:
        self.config.is_active = False
        self.config.save(update_fields=["is_active"])
        sync_daily_revenue(self.dr)
        self.dr.refresh_from_db()
        assert self.dr.accounting_sync_status == "pending"

    def test_skip_when_already_synced(self) -> None:
        self.dr.mark_synced("already-synced")
        sync_daily_revenue(self.dr)
        # Should not create a log entry since it was skipped
        assert not AccountingSyncLog.objects.filter(daily_revenue=self.dr).exists()

    @patch("orders.services.providers.snelstart.push_daily_revenue")
    def test_snelstart_sends_only_from_the_list(self, mock_push: MagicMock) -> None:
        """SnelStart verstuurt de dagomzet alleen vanaf de boekingenlijst (PLAN_SNELSTART_LIJST):
        de oude push wordt nooit aangeroepen en het oude pad telt geen mislukte poging."""
        sync_daily_revenue(self.dr)
        self.dr.refresh_from_db()
        mock_push.assert_not_called()
        assert self.dr.accounting_sync_status != "failed"
        assert self.dr.accounting_sync_attempts == 0

    @skipIf(_SNELSTART_WIP, _SNELSTART_WIP_REASON)
    @patch("orders.services.providers.snelstart.push_daily_revenue")
    def test_sync_failure_creates_log(self, mock_push: MagicMock) -> None:
        from core.exceptions import AccountingSyncError

        mock_push.side_effect = AccountingSyncError("API error")
        sync_daily_revenue(self.dr)
        log = AccountingSyncLog.objects.get(daily_revenue=self.dr)
        assert log.status == "failed"
        assert "API error" in log.error_message


class SyncDailyRevenueProviderDispatchTests(MadeFlowTestCase):
    """Tests for dispatching to correct provider."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            order_count=5,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            category_breakdown=[
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "100.00",
                    "tax": "9.00",
                },
            ],
            vat_breakdown=[{"rate": "0.0900", "base": "100.00", "amount": "9.00"}],
            payment_breakdown=[{"method": "mollie", "amount": "109.00"}],
        )

    @patch("orders.services.providers.moneybird.push_daily_revenue")
    def test_dispatch_moneybird(self, mock_push: MagicMock) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test",
                "administration_id": "123",
                "ledger_accounts_mapping": {"8001": "1234"},
            },
        )
        mock_push.return_value = "mb-123"
        sync_daily_revenue(self.dr)
        mock_push.assert_called_once()
        self.dr.refresh_from_db()
        assert self.dr.accounting_sync_status == "synced"

    @patch("orders.services.providers.exact_daily_revenue.find_list_booking", return_value=None)
    @patch("orders.services.providers.exact_daily_revenue.post_list_booking")
    def test_dispatch_exact(self, mock_push: MagicMock, _find: MagicMock) -> None:
        """Exact verstuurt de dagomzet vanaf de boekingenlijst, door de verzenddeur."""
        from orders.tests_exact_fixtures import with_setup

        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": "123"},
            list_from=date(2026, 1, 1),
        )
        with_setup(config)
        self.dr.ledger_vat_breakdown = [
            {"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"}
        ]
        self.dr.save(update_fields=["ledger_vat_breakdown"])
        mock_push.return_value = "exact-123"
        sync_daily_revenue(self.dr)
        mock_push.assert_called_once()
        self.dr.refresh_from_db()
        assert self.dr.accounting_sync_status == "synced"
        assert self.dr.accounting_provider == "exact"


class SnelStartPushDailyRevenueTests(MadeFlowTestCase):
    """Tests for SnelStart push_daily_revenue() with mocked HTTP."""

    def setUp(self) -> None:
        super().setUp()
        self.config = MagicMock()
        self.config.credentials = {
            "primary_key": "test-key",
            "bearer_token": "test-token",
        }

    @skipIf(_SNELSTART_WIP, _SNELSTART_WIP_REASON)
    @patch("orders.services.providers.snelstart.requests.post")
    def test_push_positive_amounts(self, mock_post: MagicMock) -> None:
        from orders.services.providers.snelstart import push_daily_revenue

        mock_resp = MagicMock()
        mock_resp.status_code = 201
        mock_resp.json.return_value = {"id": "snl-123"}
        mock_post.return_value = mock_resp

        export = {
            "description": "Dagomzet MadeFlow 2026-03-15 - Bakkerij (5 bestellingen)",
            "date": "2026-03-15",
            "category_breakdown": [
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "100.00",
                    "tax": "9.00",
                },
            ],
        }
        result = push_daily_revenue(self.config, export)
        assert result == "snl-123"
        mock_post.assert_called_once()

    @skipIf(_SNELSTART_WIP, _SNELSTART_WIP_REASON)
    @patch("orders.services.providers.snelstart.requests.post")
    def test_push_negative_amounts_correction(self, mock_post: MagicMock) -> None:
        from orders.services.providers.snelstart import push_daily_revenue

        mock_resp = MagicMock()
        mock_resp.status_code = 201
        mock_resp.json.return_value = {"id": "snl-456"}
        mock_post.return_value = mock_resp

        export = {
            "description": "Correctie dagomzet MadeFlow 2026-03-15",
            "date": "2026-03-15",
            "category_breakdown": [
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "-50.00",
                    "tax": "-4.50",
                },
            ],
        }
        result = push_daily_revenue(self.config, export)
        assert result == "snl-456"

    @patch("orders.services.providers.snelstart.requests.post")
    def test_push_api_failure(self, mock_post: MagicMock) -> None:
        from core.exceptions import AccountingSyncError
        from orders.services.providers.snelstart import push_daily_revenue

        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.text = "Internal Server Error"
        mock_post.return_value = mock_resp

        with self.assertRaises(AccountingSyncError):
            push_daily_revenue(self.config, {"date": "2026-03-15", "category_breakdown": []})


class MoneybirdPushDailyRevenueTests(MadeFlowTestCase):
    """Tests for Moneybird push_daily_revenue() with mocked HTTP."""

    def setUp(self) -> None:
        super().setUp()
        self.config = MagicMock()
        self.config.credentials = {
            "access_token": "test-token",
            "administration_id": "12345",
            "ledger_accounts_mapping": {
                "1300": "mb-debiteuren",
                "8001": "mb-omzet",
                "1600": "mb-btw",
            },
        }

    def _export(self) -> dict[str, object]:
        return {
            "description": "Dagomzet MadeFlow 2026-03-15",
            "date": "2026-03-15",
            "location": "Bakkerij",
            "total_incl_vat": "109.00",
            "category_breakdown": [
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "100.00",
                    "tax": "9.00",
                },
            ],
            "vat_breakdown": [{"rate": "0.0900", "base": "100.00", "amount": "9.00"}],
        }

    @staticmethod
    def _resp(status: int, payload: object) -> MagicMock:
        resp = MagicMock(status_code=status)
        resp.json.return_value = payload
        return resp

    @patch("orders.services.providers.moneybird._get_headers")
    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_push_positive_amounts(self, mock_req: MagicMock, mock_headers: MagicMock) -> None:
        from orders.services.providers.moneybird import push_daily_revenue

        mock_headers.return_value = {"Authorization": "Bearer test"}
        # Eerst de idempotentie-lookup (lege lijst -> geen match), dan de POST.
        mock_req.side_effect = [self._resp(200, []), self._resp(201, {"id": "mb-dr-123"})]

        result = push_daily_revenue(self.config, self._export())
        assert result == "mb-dr-123"

    @patch("orders.services.providers.moneybird._get_headers")
    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_idempotent_lookup_adopts_existing_id_no_post(
        self, mock_req: MagicMock, mock_headers: MagicMock
    ) -> None:
        """Lookup vindt onze referentie terug (timeout-na-POST) -> dat id, GEEN tweede POST."""
        from orders.services.providers.moneybird import push_daily_revenue

        mock_headers.return_value = {"Authorization": "Bearer test"}
        mock_req.return_value = self._resp(
            200, [{"id": "mb-existing-9", "reference": "DO20260315-Bakkerij"}]
        )

        result = push_daily_revenue(self.config, self._export())

        assert result == "mb-existing-9"
        assert mock_req.call_count == 1  # alleen de lookup, geen POST
        assert mock_req.call_args[0][0] == "GET"

    @patch("orders.services.providers.moneybird._get_headers")
    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_no_match_posts_as_before(self, mock_req: MagicMock, mock_headers: MagicMock) -> None:
        """Ander document zonder onze referentie op dezelfde dag -> gewoon posten."""
        from orders.services.providers.moneybird import push_daily_revenue

        mock_headers.return_value = {"Authorization": "Bearer test"}
        mock_req.side_effect = [
            self._resp(200, [{"id": "mb-other", "reference": "DO20260315-AndereLoc"}]),
            self._resp(201, {"id": "mb-new"}),
        ]

        result = push_daily_revenue(self.config, self._export())

        assert result == "mb-new"
        assert mock_req.call_count == 2
        assert mock_req.call_args_list[1][0][0] == "POST"

    @patch("orders.services.providers.moneybird._get_headers")
    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_lookup_failure_is_fail_closed_no_post(
        self, mock_req: MagicMock, mock_headers: MagicMock
    ) -> None:
        """Lookup-fout (non-200) -> AccountingSyncError, geen blinde POST."""
        from core.exceptions import AccountingSyncError
        from orders.services.providers.moneybird import push_daily_revenue

        mock_headers.return_value = {"Authorization": "Bearer test"}
        failed = self._resp(500, None)
        failed.text = "boom"
        mock_req.return_value = failed

        with self.assertRaises(AccountingSyncError):
            push_daily_revenue(self.config, self._export())
        assert mock_req.call_count == 1  # geen POST na een mislukte lookup

    @patch("orders.services.providers.moneybird._get_headers")
    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_correction_gets_unique_reference(
        self, mock_req: MagicMock, mock_headers: MagicMock
    ) -> None:
        """Correctie krijgt een -C<id>-referentie, dus de originele match botst niet."""
        from orders.services.providers.moneybird import push_daily_revenue

        mock_headers.return_value = {"Authorization": "Bearer test"}
        mock_req.side_effect = [
            self._resp(200, [{"id": "mb-orig", "reference": "DO20260315-Bakkerij"}]),
            self._resp(201, {"id": "mb-corr"}),
        ]

        export = self._export()
        export["is_correction"] = True
        export["id"] = 42
        result = push_daily_revenue(self.config, export)

        # De originele referentie matchte NIET (correctie heeft -C42) -> POST.
        assert result == "mb-corr"
        post_payload = mock_req.call_args_list[1][0][3]
        assert post_payload["general_journal_document"]["reference"] == "DO20260315-Bakkerij-C42"

    @patch("orders.services.providers.moneybird._get_headers")
    def test_missing_mapping_raises_error(self, mock_headers: MagicMock) -> None:
        from core.exceptions import AccountingSyncError
        from orders.services.providers.moneybird import push_daily_revenue

        mock_headers.return_value = {"Authorization": "Bearer test"}
        self.config.credentials = {
            "access_token": "test-token",
            "administration_id": "12345",
        }
        with self.assertRaises(AccountingSyncError):
            push_daily_revenue(self.config, {"date": "2026-03-15"})


# De Exact-dagomzet heeft eigen tests in orders/tests_exact_daily_revenue.py.


class SyncDailyRevenueNetworkErrorTests(MadeFlowTestCase):
    """COMMIT_1: netwerk-/onverwachte fouten markeren failed + zetten het belletje.

    Voorheen viel een timeout in de bare ``except Exception`` (stil, status bleef
    pending, geen log, geen alert). Moneybird als provider zodat het echte
    push-pad bereikt wordt; ``ledger_accounts_mapping`` gevuld zodat de
    mapping-validatie niet eerder een ``AccountingSyncError`` gooit.
    """

    _ALERT_TYPE = "daily_revenue_sync_failed"

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "administration_id": "123",
                "ledger_accounts_mapping": {"8001": "ledger-x"},
            },
        )
        self.dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            order_count=5,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            category_breakdown=[
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "100.00",
                    "tax": "9.00",
                },
            ],
            vat_breakdown=[{"rate": "0.0900", "base": "100.00", "amount": "9.00"}],
            payment_breakdown=[{"method": "mollie", "amount": "109.00"}],
        )

    def _open_alerts(self) -> int:
        return Alert.objects.filter(
            tenant=self.tenant, alert_type=self._ALERT_TYPE, is_read=False
        ).count()

    @patch("orders.services.providers.moneybird.push_daily_revenue")
    def test_timeout_marks_failed_logs_and_alerts(self, mock_push: MagicMock) -> None:
        mock_push.side_effect = requests.Timeout("read timed out")

        sync_daily_revenue(self.dr)
        self.dr.refresh_from_db()

        # Bewijs dat de push echt bereikt is (niet door mapping-validatie afgevangen).
        mock_push.assert_called_once()
        assert self.dr.accounting_sync_status == "failed"
        assert self.dr.accounting_sync_attempts == 1
        # Geen halve state: nooit een external_id bij een mislukte push.
        assert self.dr.accounting_external_id == ""
        log = AccountingSyncLog.objects.get(daily_revenue=self.dr)
        assert log.status == "failed"
        assert log.record_type == "daily_revenue"
        assert self._open_alerts() == 1

    @patch("orders.services.providers.moneybird.push_daily_revenue")
    def test_unexpected_error_marks_failed_and_alerts(self, mock_push: MagicMock) -> None:
        # Programmeerfout (geen AccountingSyncError/RequestException): nooit meer stil.
        mock_push.side_effect = ValueError("boom")

        sync_daily_revenue(self.dr)
        self.dr.refresh_from_db()

        assert self.dr.accounting_sync_status == "failed"
        assert AccountingSyncLog.objects.filter(daily_revenue=self.dr, status="failed").exists()
        assert self._open_alerts() == 1

    @patch("orders.services.providers.moneybird.push_daily_revenue")
    def test_fifth_attempt_marks_failed_permanent(self, mock_push: MagicMock) -> None:
        # Bestaand mechanisme (mark_sync_failed): na 5 pogingen failed_permanent.
        self.dr.accounting_sync_attempts = 4
        self.dr.save(update_fields=["accounting_sync_attempts"])
        mock_push.side_effect = requests.Timeout("read timed out")

        sync_daily_revenue(self.dr)
        self.dr.refresh_from_db()

        assert self.dr.accounting_sync_status == "failed_permanent"

    @patch(
        "alerts.services.AlertService.create_or_update_daily_revenue_sync_alert",
        side_effect=Exception("alert kapot"),
    )
    @patch(
        "orders.services.providers.moneybird.push_daily_revenue",
        side_effect=requests.Timeout("read timed out"),
    )
    def test_alert_failure_does_not_break_sync(
        self, mock_push: MagicMock, mock_alert: MagicMock
    ) -> None:
        # Fire-and-forget: een kapotte alert-laag mag het sync-pad niet laten klappen.
        sync_daily_revenue(self.dr)  # mag niet raisen
        self.dr.refresh_from_db()
        assert self.dr.accounting_sync_status == "failed"


class ConfigLastSyncStampTests(MadeFlowTestCase):
    """Een geslaagde boeking stempelt AccountingConfig.last_sync_at.

    De koppelkaart toont dat veld als "laatste sync". Het werd nergens
    geschreven, dus stond het bij een bakkerij op leeg terwijl er elke nacht geboekt werd
    (prod-bevinding 26-07-2026).
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test",
                "administration_id": "123",
                "ledger_accounts_mapping": {"8001": "1234"},
            },
        )
        self.dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            order_count=1,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            category_breakdown=[
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "100.00",
                    "tax": "9.00",
                },
            ],
            vat_breakdown=[{"rate": "0.0900", "base": "100.00", "amount": "9.00"}],
            payment_breakdown=[{"method": "mollie", "amount": "109.00"}],
        )

    @patch("orders.services.providers.moneybird.push_daily_revenue")
    def test_successful_daily_revenue_sync_stamps_config(self, mock_push: MagicMock) -> None:
        mock_push.return_value = "mb-123"
        self.assertIsNone(self.config.last_sync_at)

        sync_daily_revenue(self.dr)

        self.config.refresh_from_db()
        self.assertIsNotNone(self.config.last_sync_at)

    @patch("orders.services.providers.moneybird.push_daily_revenue")
    def test_failed_sync_leaves_stamp_empty(self, mock_push: MagicMock) -> None:
        from core.exceptions import AccountingSyncError

        mock_push.side_effect = AccountingSyncError("Moneybird down")

        sync_daily_revenue(self.dr)

        self.config.refresh_from_db()
        self.assertIsNone(self.config.last_sync_at)
