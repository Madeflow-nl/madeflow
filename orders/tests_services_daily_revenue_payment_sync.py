"""Tests: betalingen op de dagomzet als externe verkoopfactuur (COMMIT_7a).

HTTP gemockt in ``moneybird_daily_revenue``. Rekening per methode: contant/pin op het
grootboek van het kasboek, bitcoin op de wallet, Mollie/cod op grootboek 1300.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, AccountingSyncLog, DailyRevenue
from orders.services.daily_revenue_payment_sync import payment_target, sync_daily_revenue_payments

MODULE = "orders.services.providers.moneybird_daily_revenue"


def _resp(status: int, body: Any) -> MagicMock:
    return MagicMock(status_code=status, json=lambda: body, text=str(body))


def _credentials(**extra: Any) -> dict[str, Any]:
    return {
        "access_token": "t",
        "refresh_token": "r",
        "expires_at": 9999999999,
        "administration_id": "adm",
        "ledger_accounts_mapping": {"8001": "acc-laag", "1300": "ledger-tussen"},
        "financial_accounts": [{"id": "fin-kas"}, {"id": "fin-btc"}],
        "ledger_accounts": [
            {"id": "ledger-kas", "financial_account_id": "fin-kas"},
            {"id": "ledger-btc", "financial_account_id": "fin-btc"},
            {"id": "ledger-tussen", "financial_account_id": ""},
        ],
        "cash_financial_account_id": "fin-kas",
        "bitcoin_financial_account_id": "fin-btc",
        **extra,
    }


@patch(f"{MODULE}._get_headers", return_value={})
@patch(f"{MODULE}._request_with_retry")
class DailyRevenuePaymentSyncTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials=_credentials()
        )

    def _dr(self, breakdown: list[dict[str, str]], **extra: Any) -> DailyRevenue:
        total = sum((Decimal(p["amount"]) for p in breakdown), Decimal("0.00"))
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "date": date(2026, 10, 1),
            "total_incl_vat": total,
            "payment_breakdown": breakdown,
            "accounting_sync_status": "synced",
            "accounting_external_id": "ext-1",
            "accounting_document_type": "external_invoice",
            "accounting_payment_status": "pending",
        }
        fields.update(extra)
        return DailyRevenue.objects.create(**fields)

    def _posts(self, mock_req: MagicMock) -> list[dict[str, str]]:
        return [c[0][3]["payment"] for c in mock_req.call_args_list if c[0][0] == "POST"]

    def test_one_payment_per_method_on_the_right_account(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        dr = self._dr(
            [
                {"method": "pin", "amount": "196.47"},
                {"method": "contant", "amount": "59.97"},
                {"method": "mollie", "amount": "40.99"},
                {"method": "bitcoin", "amount": "5.00"},
            ]
        )
        mock_req.side_effect = [_resp(200, {"payments": []})] + [
            _resp(201, {"id": f"p{i}"}) for i in range(4)
        ]
        sync_daily_revenue_payments(dr)
        posts = self._posts(mock_req)
        by_tid = {p["transaction_identifier"]: p for p in posts}
        # Op het kasgrootboek, niet op het kasboek-account: dat laatste zet Moneybird
        # op "Te rubriceren ontvangen betalingen" (prod, 29-09-2026).
        for tid in ("DO20261001-Overig-pin", "DO20261001-Overig-contant"):
            self.assertEqual(by_tid[tid]["ledger_account_id"], "ledger-kas")
            self.assertNotIn("financial_account_id", by_tid[tid])
        self.assertEqual(by_tid["DO20261001-Overig-bitcoin"]["ledger_account_id"], "ledger-btc")
        mollie = by_tid["DO20261001-Overig-mollie"]
        self.assertEqual(mollie["ledger_account_id"], "ledger-tussen")
        self.assertNotIn("financial_account_id", mollie)
        self.assertEqual(sum(Decimal(p["price"]) for p in posts), dr.total_incl_vat)
        self.assertTrue(all(p["payment_date"] == "2026-10-01" for p in posts))
        dr.refresh_from_db()
        self.assertEqual(dr.accounting_payment_status, "synced")
        self.assertEqual(
            set(dr.accounting_payment_external_ids), {"pin", "contant", "mollie", "bitcoin"}
        )

    def test_contant_uit_twee_lades_twee_betalingen(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        """PLAN_KASLADES: contant per la een eigen betaling op de kasrekening van die la."""
        self.config.credentials["kasla_financial_accounts"] = {"7": "fin-markt"}
        self.config.credentials["financial_accounts"].append({"id": "fin-markt"})
        self.config.credentials["ledger_accounts"].append(
            {"id": "ledger-kas-markt", "financial_account_id": "fin-markt"}
        )
        self.config.save(update_fields=["credentials"])
        dr = self._dr(
            [
                {"method": "contant", "amount": "10.00"},
                {"method": "contant", "amount": "20.00", "kaslade": "7"},
            ]
        )
        mock_req.side_effect = [
            _resp(200, {"payments": []}),
            _resp(201, {"id": "p1"}),
            _resp(201, {"id": "p2"}),
        ]
        sync_daily_revenue_payments(dr)
        by_tid = {p["transaction_identifier"]: p for p in self._posts(mock_req)}
        self.assertEqual(by_tid["DO20261001-Overig-contant"]["ledger_account_id"], "ledger-kas")
        self.assertEqual(
            by_tid["DO20261001-Overig-contant@7"]["ledger_account_id"], "ledger-kas-markt"
        )
        dr.refresh_from_db()
        self.assertEqual(set(dr.accounting_payment_external_ids), {"contant", "contant@7"})

    def test_la_zonder_kasrekening_telt_als_de_standaardla(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        self.assertEqual(payment_target(self.config, "contant@7"), ("", "ledger-kas"))

    def test_cod_goes_to_the_intermediate_ledger(self, mock_req: MagicMock, _h: MagicMock) -> None:
        self.assertEqual(payment_target(self.config, "cod"), ("", "ledger-tussen"))

    def test_missing_cash_account_fails_closed(self, mock_req: MagicMock, _h: MagicMock) -> None:
        self.config.credentials.pop("cash_financial_account_id")
        self.config.save()
        dr = self._dr([{"method": "contant", "amount": "10.00"}])
        sync_daily_revenue_payments(dr)
        mock_req.assert_not_called()
        dr.refresh_from_db()
        self.assertEqual(
            (dr.accounting_payment_status, dr.accounting_sync_status), ("failed", "synced")
        )
        self.assertTrue(
            AccountingSyncLog.objects.filter(daily_revenue=dr, status="failed").exists()
        )

    def test_unknown_account_id_fails_closed(self, mock_req: MagicMock, _h: MagicMock) -> None:
        self.config.credentials["bitcoin_financial_account_id"] = "fin-opgeheven"
        self.config.save()
        dr = self._dr([{"method": "bitcoin", "amount": "5.00"}])
        sync_daily_revenue_payments(dr)
        mock_req.assert_not_called()
        dr.refresh_from_db()
        self.assertEqual(dr.accounting_payment_status, "failed")

    def test_retry_only_posts_missing_methods(self, mock_req: MagicMock, _h: MagicMock) -> None:
        dr = self._dr(
            [{"method": "contant", "amount": "10.00"}, {"method": "mollie", "amount": "5.00"}],
            accounting_payment_status="failed",
            accounting_payment_external_ids={"contant": "p-done"},
        )
        mock_req.side_effect = [_resp(200, {"payments": []}), _resp(201, {"id": "p-mollie"})]
        sync_daily_revenue_payments(dr)
        self.assertEqual(
            [p["transaction_identifier"] for p in self._posts(mock_req)],
            ["DO20261001-Overig-mollie"],
        )

    def test_payment_already_in_moneybird_is_adopted(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        dr = self._dr([{"method": "mollie", "amount": "5.00"}])
        mock_req.side_effect = [
            _resp(
                200,
                {
                    "payments": [
                        {"id": "p-exists", "transaction_identifier": "DO20261001-Overig-mollie"}
                    ]
                },
            )
        ]
        sync_daily_revenue_payments(dr)
        self.assertEqual(self._posts(mock_req), [])
        dr.refresh_from_db()
        self.assertEqual(dr.accounting_payment_external_ids, {"mollie": "p-exists"})

    def test_partial_failure_keeps_done_ids(self, mock_req: MagicMock, _h: MagicMock) -> None:
        dr = self._dr(
            [{"method": "contant", "amount": "10.00"}, {"method": "mollie", "amount": "5.00"}]
        )
        mock_req.side_effect = [
            _resp(200, {"payments": []}),
            _resp(201, {"id": "p-kas"}),
            _resp(500, "boom"),
        ]
        sync_daily_revenue_payments(dr)
        dr.refresh_from_db()
        self.assertEqual(dr.accounting_payment_external_ids, {"contant": "p-kas"})
        self.assertEqual(dr.accounting_payment_status, "failed")

    def test_journal_records_never_get_payments(self, mock_req: MagicMock, _h: MagicMock) -> None:
        dr = self._dr(
            [{"method": "contant", "amount": "10.00"}], accounting_document_type="journal"
        )
        sync_daily_revenue_payments(dr)
        mock_req.assert_not_called()

    def test_other_tenant_accounts_never_used(self, mock_req: MagicMock, _h: MagicMock) -> None:
        self.other_tenant.accounting_enabled = True
        self.other_tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="moneybird",
            is_active=True,
            credentials=_credentials(
                cash_financial_account_id="fin-kas-b",
                financial_accounts=[{"id": "fin-kas-b"}],
                ledger_accounts=[{"id": "ledger-kas-b", "financial_account_id": "fin-kas-b"}],
            ),
        )
        dr = self._dr([{"method": "contant", "amount": "10.00"}], tenant=self.other_tenant)
        mock_req.side_effect = [_resp(200, {"payments": []}), _resp(201, {"id": "p-b"})]
        sync_daily_revenue_payments(dr)
        self.assertEqual(self._posts(mock_req)[0]["ledger_account_id"], "ledger-kas-b")

    def test_old_ledger_cache_is_refreshed_once_for_the_cash_ledger(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        # Cache van vóór de koppeling grootboek→rekening: zonder financial_account_id.
        self.config.credentials["ledger_accounts"] = [{"id": "ledger-kas"}]
        self.config.save()
        vers = [{"id": "ledger-kas", "financial_account_id": "fin-kas"}]
        with patch(
            "orders.services.providers.moneybird.fetch_ledger_accounts", return_value=vers
        ) as fetch:
            self.assertEqual(payment_target(self.config, "contant"), ("", "ledger-kas"))
        fetch.assert_called_once()

    def test_cashbook_without_ledger_fails_closed(self, mock_req: MagicMock, _h: MagicMock) -> None:
        self.config.credentials["ledger_accounts"] = []
        self.config.save()
        dr = self._dr([{"method": "contant", "amount": "10.00"}])
        with patch("orders.services.providers.moneybird.fetch_ledger_accounts", return_value=[]):
            sync_daily_revenue_payments(dr)
        self.assertEqual(self._posts(mock_req), [])
        dr.refresh_from_db()
        self.assertEqual(dr.accounting_payment_status, "failed")


class DailyRevenuePaymentRetryTests(TwoTenantTestCase):
    """COMMIT_7b: de nachtrun herkanst betalingen; de melding telt ze mee."""

    def setUp(self) -> None:
        super().setUp()
        for tenant in (self.tenant, self.other_tenant):
            tenant.accounting_enabled = True
            tenant.save(update_fields=["accounting_enabled"])
            AccountingConfig.objects.create(
                tenant=tenant, provider="moneybird", is_active=True, credentials=_credentials()
            )

    def _dr(self, tenant: Any, day: int, payment_status: str, **extra: Any) -> DailyRevenue:
        fields: dict[str, Any] = {
            "tenant": tenant,
            "date": date(2026, 10, day),
            "accounting_sync_status": "synced",
            "accounting_external_id": f"ext-{day}",
            "accounting_document_type": "external_invoice",
            "accounting_payment_status": payment_status,
        }
        fields.update(extra)
        return DailyRevenue.objects.create(**fields)

    @patch("orders.services.daily_revenue_payment_sync.sync_daily_revenue_payments")
    def test_nightly_run_retries_only_open_payments_of_own_tenant(
        self, mock_sync: MagicMock
    ) -> None:
        from orders.management.commands.generate_daily_revenue import Command

        pending = self._dr(self.tenant, 1, "pending")
        failed = self._dr(self.tenant, 2, "failed")
        self._dr(self.tenant, 3, "failed_permanent")
        self._dr(self.tenant, 4, "skipped")
        self._dr(self.tenant, 5, "failed", accounting_document_type="journal")
        self._dr(self.other_tenant, 6, "failed")
        Command()._sync_pending(self.tenant, dry_run=False)
        self.assertEqual({c[0][0].pk for c in mock_sync.call_args_list}, {pending.pk, failed.pk})

    def test_alert_counts_payment_failures_in_a_whole_sentence(self) -> None:
        from alerts.models import Alert
        from alerts.services import AlertService

        self._dr(self.tenant, 1, "failed")
        self._dr(self.tenant, 2, "failed_permanent")
        AlertService.create_or_update_daily_revenue_sync_alert(self.tenant)
        alert = Alert.objects.get(
            tenant=self.tenant, alert_type="daily_revenue_sync_failed", is_read=False
        )
        self.assertEqual(
            alert.message, "2 dagomzet-betalingen niet geregistreerd in de boekhouding"
        )
        self.assertFalse(
            Alert.objects.filter(
                tenant=self.other_tenant, alert_type="daily_revenue_sync_failed"
            ).exists()
        )


@patch(f"{MODULE}._get_headers", return_value={})
@patch(f"{MODULE}._request_with_retry")
class DailyRevenueCorrectionPaymentTests(TwoTenantTestCase):
    """COMMIT_9: een correctie krijgt betalingen met hetzelfde teken per methode."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials=_credentials()
        )

    def test_negative_payments_per_method(self, mock_req: MagicMock, _h: MagicMock) -> None:
        dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 9, 28),
            booking_date=date(2026, 10, 3),
            is_correction=True,
            total_incl_vat=Decimal("-15.90"),
            payment_breakdown=[
                {"method": "contant", "amount": "-10.90"},
                {"method": "mollie", "amount": "-5.00"},
            ],
            accounting_sync_status="synced",
            accounting_external_id="ext-c",
            accounting_document_type="external_invoice",
            accounting_payment_status="pending",
        )
        mock_req.side_effect = [
            _resp(200, {"payments": []}),
            _resp(201, {"id": "p1"}),
            _resp(201, {"id": "p2"}),
        ]
        sync_daily_revenue_payments(dr)
        posts = [c[0][3]["payment"] for c in mock_req.call_args_list if c[0][0] == "POST"]
        self.assertEqual(
            [(p["price"], p["payment_date"]) for p in posts],
            [("-10.90", "2026-10-03"), ("-5.00", "2026-10-03")],
        )
        self.assertTrue(
            all(
                p["transaction_identifier"].startswith(f"DO20261003-Overig-C{dr.pk}-")
                for p in posts
            )
        )


class DailyRevenuePaymentRecoveryTests(TwoTenantTestCase):
    """Koude-blik-fix 3: geen dubbele poging in de eerste nacht, en altijd een weg terug."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials=_credentials()
        )

    def _dr(self, day: int, status: str, **extra: Any) -> DailyRevenue:
        fields: dict[str, Any] = {
            "tenant": self.tenant, "date": date(2026, 10, day), "accounting_sync_status": "synced",
            "accounting_external_id": f"ext-{day}", "accounting_document_type": "external_invoice",
            "accounting_payment_status": status,
        }  # fmt: skip
        fields.update(extra)
        return DailyRevenue.objects.create(**fields)

    @patch("orders.services.daily_revenue_payment_sync.sync_daily_revenue_payments")
    def test_nachtrun_slaat_vannacht_geboekte_dag_over(self, mock_sync: MagicMock) -> None:
        from django.utils import timezone

        from orders.management.commands.generate_daily_revenue import Command

        old = self._dr(1, "failed")
        self._dr(2, "failed", accounting_synced_at=timezone.now())
        Command()._sync_pending(self.tenant, dry_run=False)
        self.assertEqual([c[0][0].pk for c in mock_sync.call_args_list], [old.pk])

    @patch(f"{MODULE}._get_headers", return_value={})
    @patch(f"{MODULE}._request_with_retry")
    def test_knop_herkanst_ook_definitief_mislukte_betalingen(
        self, mock_req: MagicMock, _h: MagicMock
    ) -> None:
        from orders.services.daily_revenue_payment_sync import retry_daily_revenue_payments

        dr = self._dr(3, "failed_permanent", accounting_payment_attempts=5,
                      payment_breakdown=[{"method": "contant", "amount": "10.00"}])  # fmt: skip
        mock_req.side_effect = [_resp(200, {"payments": []}), _resp(201, {"id": "p-1"})]
        self.assertEqual(
            retry_daily_revenue_payments(self.tenant, date(2026, 10, 1), date(2026, 10, 31)), 0
        )
        dr.refresh_from_db()
        self.assertEqual(dr.accounting_payment_status, "synced")
