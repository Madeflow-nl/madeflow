"""Koude blik 2 (27 sep 2026): unchecked zichtbaar, geen dagomzet voor vandaag, herkansing op boekdatum."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.urls import reverse
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import AccountingConfig, AccountingDriftFinding, DailyRevenue
from orders.services.accounting_drift import (
    drift_findings_for_screen,
    summarize_drift_from_findings,
)


class UncheckedEindtoetsZichtbaarTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )
        AccountingDriftFinding.objects.create(
            tenant=self.tenant, record_type="vat_report", record_id=202610, record_date=date(2026, 10, 1),
            status="unchecked", label="btw-controle oktober 2026", detail="Niet gecontroleerd: 403",
            checked_at=timezone.now(),
        )  # fmt: skip
        AccountingDriftFinding.objects.create(
            tenant=self.tenant, record_type="daily_revenue", record_id=7, record_date=date(2026, 10, 1),
            status="unchecked", label="dagomzet 01-10-2026", checked_at=timezone.now(),
        )  # fmt: skip

    def test_unchecked_eindtoets_telt_mee_in_alarm_dagomzet_niet(self) -> None:
        count, message = summarize_drift_from_findings(self.tenant)
        self.assertEqual(count, 1)
        self.assertIn("btw-controle oktober 2026: kon niet gecontroleerd worden", message)

    def test_scherm_toont_rij_in_plaats_van_alles_sluit_aan(self) -> None:
        open_rows, _, _ = drift_findings_for_screen(self.tenant)
        self.assertEqual([r.record_id for r in open_rows], [202610])
        response = self.client.get(reverse("orders:boekhouding_controle"))
        self.assertContains(response, "Niet gecontroleerd: 403")
        self.assertNotContains(response, "Geboekt &euro;&nbsp;None")


class SyncKnopGeenDagomzetVoorVandaagTests(FrozenTimeMixin, MadeFlowTestCase):
    FIXED_NOW = datetime(2026, 10, 7, 12, 0, 0)  # woensdag

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )

    @patch(
        "orders.services.daily_revenue_payment_sync.retry_daily_revenue_payments", return_value=0
    )
    @patch("orders.services.daily_revenue.generate_daily_revenue_range")
    def test_knop_genereert_tot_en_met_gisteren(
        self, mock_gen: MagicMock, _retry: MagicMock
    ) -> None:
        self.client.post(reverse("orders:reports_sync"), {"period": "week", "offset": "0"})
        _tenant, _from, to = mock_gen.call_args[0]
        self.assertEqual(to, date(2026, 10, 6))


class HerkansingOpBoekdatumTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )

    @patch("orders.services.daily_revenue_payment_sync.sync_daily_revenue_payments")
    def test_correctie_van_oktober_voor_septemberdag_wordt_meegenomen(
        self, mock_sync: MagicMock
    ) -> None:
        from orders.services.daily_revenue_payment_sync import retry_daily_revenue_payments

        correction = DailyRevenue.objects.create(
            tenant=self.tenant, date=date(2026, 9, 28), booking_date=date(2026, 10, 3), is_correction=True,
            total_incl_vat=Decimal("-10.90"), accounting_sync_status="synced",
            accounting_document_type="external_invoice", accounting_payment_status="failed_permanent",
        )  # fmt: skip
        retry_daily_revenue_payments(self.tenant, date(2026, 10, 1), date(2026, 10, 31))
        self.assertEqual([c[0][0].pk for c in mock_sync.call_args_list], [correction.pk])
