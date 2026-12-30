"""Tests: cutover van memoriaal naar externe verkoopfactuur (COMMIT_5, ADR-0014).

Boekdatum vóór 1 okt 2026 = memoriaal (bestaand pad), op of na = externe factuur (in deze
commit nog een fail-closed stub). Een correctie boekt op haar eigen boekdatum.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import override_settings

from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import AccountingConfig, AccountingSyncLog, DailyRevenue
from orders.models.accounting import DailyRevenueDocumentType
from orders.services.accounting_sync import (
    daily_revenue_document_type,
    external_invoice_cutover,
    sync_daily_revenue,
)

MB_CREDENTIALS = {
    "access_token": "t",
    "refresh_token": "r",
    "expires_at": 9999999999,
    "administration_id": "123",
    "ledger_accounts_mapping": {"8001": "acc-laag"},
}


class DailyRevenueCutoverTests(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 10, 5, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        for tenant in (self.tenant, self.other_tenant):
            tenant.accounting_enabled = True
            tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials=dict(MB_CREDENTIALS),
        )

    def _dr(self, day: date, tenant: Tenant | None = None, **extra: Any) -> DailyRevenue:
        return DailyRevenue.objects.create(
            tenant=tenant or self.tenant,
            date=day,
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
                }
            ],
            vat_breakdown=[{"rate": "0.0900", "base": "100.00", "amount": "9.00"}],
            payment_breakdown=[{"method": "mollie", "amount": "109.00"}],
            **extra,
        )

    @patch("orders.services.providers.moneybird.push_daily_revenue")
    def test_verzendpoging_is_zichtbaar_voordat_het_pakket_antwoordt(self, push: MagicMock) -> None:
        dr = self._dr(date(2026, 9, 20))

        def onderweg(*args: object) -> str:
            self.assertTrue(dr.sync_logs.filter(status="pending", provider="moneybird").exists())
            return "voorbeeld-boeking"

        push.side_effect = onderweg
        sync_daily_revenue(dr)
        push.assert_called_once()
        self.assertEqual(dr.sync_logs.get().status, "synced")

    def test_helper_on_the_boundary(self) -> None:
        self.assertEqual(
            daily_revenue_document_type(self._dr(date(2026, 9, 30)), "moneybird"), "journal"
        )
        self.assertEqual(
            daily_revenue_document_type(self._dr(date(2026, 10, 1)), "moneybird"),
            "external_invoice",
        )

    def test_other_providers_always_journal(self) -> None:
        dr = self._dr(date(2026, 10, 2))
        self.assertEqual(daily_revenue_document_type(dr, "exact"), "journal")
        self.assertEqual(daily_revenue_document_type(dr, "snelstart"), "journal")

    def test_correction_follows_own_booking_date(self) -> None:
        """Annulering op 3 okt van een omzetdag 28 sep: boekt op 3 okt, dus externe factuur."""
        correction = self._dr(date(2026, 9, 28), is_correction=True, booking_date=date(2026, 10, 3))
        self.assertEqual(daily_revenue_document_type(correction, "moneybird"), "external_invoice")
        self.assertEqual(correction.to_export_dict()["date"], "2026-10-03")

    def test_normal_day_exports_its_own_date(self) -> None:
        self.assertEqual(self._dr(date(2026, 9, 30)).to_export_dict()["date"], "2026-09-30")

    @override_settings(MONEYBIRD_EXTERNAL_INVOICE_CUTOVER=date(2026, 9, 1))
    def test_feature_server_override_moves_the_boundary(self) -> None:
        self.assertEqual(external_invoice_cutover(), date(2026, 9, 1))
        self.assertEqual(
            daily_revenue_document_type(self._dr(date(2026, 9, 15)), "moneybird"),
            "external_invoice",
        )

    def test_default_cutover_is_first_of_october(self) -> None:
        self.assertEqual(external_invoice_cutover(), date(2026, 10, 1))

    @patch("orders.services.providers.moneybird.push_daily_revenue")
    def test_before_cutover_uses_journal_and_records_type(self, mock_push: MagicMock) -> None:
        mock_push.return_value = "mb-1"
        dr = self._dr(date(2026, 9, 30))
        sync_daily_revenue(dr)
        dr.refresh_from_db()
        mock_push.assert_called_once()
        self.assertEqual(
            (dr.accounting_sync_status, dr.accounting_document_type), ("synced", "journal")
        )

    @patch("orders.services.accounting_sync._notify_daily_revenue_sync_alert")
    @patch("orders.services.providers.moneybird.push_daily_revenue")
    def test_after_cutover_without_breakdown_fails_closed(
        self, mock_push: MagicMock, mock_alert: MagicMock
    ) -> None:
        dr = self._dr(date(2026, 10, 1))
        sync_daily_revenue(dr)
        dr.refresh_from_db()
        mock_push.assert_not_called()
        self.assertEqual(dr.accounting_sync_status, "failed")
        self.assertEqual(dr.accounting_external_id, "")
        log = AccountingSyncLog.objects.get(daily_revenue=dr)
        self.assertIn("niets geboekt", log.error_message)
        mock_alert.assert_called_once()

    @patch("orders.services.providers.moneybird.push_daily_revenue")
    def test_retry_after_cutover_of_old_day_stays_journal(self, mock_push: MagicMock) -> None:
        mock_push.return_value = "mb-2"
        dr = self._dr(
            date(2026, 9, 30), accounting_sync_status="failed", accounting_sync_attempts=1
        )
        sync_daily_revenue(dr)
        dr.refresh_from_db()
        mock_push.assert_called_once()
        self.assertEqual(dr.accounting_document_type, DailyRevenueDocumentType.JOURNAL)

    @patch("orders.services.providers.moneybird.push_daily_revenue")
    def test_other_tenant_routed_with_own_config(self, mock_push: MagicMock) -> None:
        other_config = AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="moneybird",
            is_active=True,
            credentials=dict(MB_CREDENTIALS),
        )
        mock_push.return_value = "mb-3"
        sync_daily_revenue(self._dr(date(2026, 9, 30), tenant=self.other_tenant))
        self.assertEqual(mock_push.call_args[0][0].pk, other_config.pk)


class CutoverSettingDefaultTests(TwoTenantTestCase):
    def test_zonder_env_is_de_setting_leeg_en_geldt_1_oktober(self) -> None:
        from django.conf import settings

        self.assertIsNone(settings.MONEYBIRD_EXTERNAL_INVOICE_CUTOVER)
        self.assertEqual(external_invoice_cutover(), date(2026, 10, 1))
