"""Tests voor de directe in-app melding bij een boekhoud-sync-fout.

Twee gaten uit deze commit: (a) de alert wordt direct bij een fout aangeroepen
(niet pas door de nachtelijke cron), (b) `failed_permanent` telt mee. De
idempotentie van `create_or_update_sync_alert` bestond al en wordt hier geborgd.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import requests
from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from core.exceptions import AccountingSyncError
from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, Invoice, Order
from orders.services.accounting_sync import sync_invoice

_ALERT_TYPE = "accounting_sync_failed"


def _open_alerts(tenant: Tenant) -> int:
    return Alert.objects.filter(tenant=tenant, alert_type=_ALERT_TYPE, is_read=False).count()


def _make_invoice(tenant: Tenant, number: str, *, status: str = "failed") -> Invoice:
    return Invoice.objects.create(
        tenant=tenant,
        invoice_number=number,
        invoice_date=date(2026, 6, 1),
        due_date=date(2026, 6, 15),
        total_excl_vat=Decimal("100.00"),
        total_vat=Decimal("9.00"),
        total_incl_vat=Decimal("109.00"),
        accounting_sync_status=status,
    )


class CreateOrUpdateSyncAlertTests(TwoTenantTestCase):
    """Het tellen/idempotente gedrag van create_or_update_sync_alert."""

    def test_failed_permanent_counts(self) -> None:
        _make_invoice(self.tenant, "MF-2026-0001", status="failed_permanent")
        AlertService.create_or_update_sync_alert(self.tenant)
        self.assertEqual(_open_alerts(self.tenant), 1)

    def test_idempotent_multiple_failures_single_alert(self) -> None:
        _make_invoice(self.tenant, "MF-2026-0002", status="failed")
        _make_invoice(self.tenant, "MF-2026-0003", status="failed_permanent")
        AlertService.create_or_update_sync_alert(self.tenant)
        AlertService.create_or_update_sync_alert(self.tenant)
        self.assertEqual(_open_alerts(self.tenant), 1)

    def test_zero_failures_dismisses_alert(self) -> None:
        invoice = _make_invoice(self.tenant, "MF-2026-0004", status="failed")
        AlertService.create_or_update_sync_alert(self.tenant)
        self.assertEqual(_open_alerts(self.tenant), 1)
        # Fout opgelost -> teller 0 -> alert opgeruimd.
        invoice.accounting_sync_status = "synced"
        invoice.save(update_fields=["accounting_sync_status"])
        AlertService.create_or_update_sync_alert(self.tenant)
        self.assertEqual(_open_alerts(self.tenant), 0)

    def test_tenant_isolation(self) -> None:
        _make_invoice(self.tenant, "MF-2026-0005", status="failed")
        AlertService.create_or_update_sync_alert(self.tenant)
        self.assertEqual(_open_alerts(self.tenant), 1)
        self.assertEqual(_open_alerts(self.other_tenant), 0)

    def test_alert_links_to_filtered_failed_list(self) -> None:
        # De melding landt op dezelfde gefilterde lijst als de doorklik vanuit
        # de instellingen-tab, niet op de volledige facturenlijst.
        _make_invoice(self.tenant, "MF-2026-0006", status="failed")
        AlertService.create_or_update_sync_alert(self.tenant)
        alert = Alert.objects.get(tenant=self.tenant, alert_type=_ALERT_TYPE, is_read=False)
        self.assertEqual(alert.link, "/orders/facturen/?accounting_sync_status=failed")


class SyncInvoiceAlertIntegrationTests(TwoTenantTestCase):
    """sync_invoice triggert de melding direct, fire-and-forget-veilig."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("109.00"),
            total_tax=Decimal("9.00"),
        )
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0100",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
        )
        order.invoice = self.invoice
        order.save(update_fields=["invoice"])

    @patch(
        "orders.services.providers.moneybird.push_invoice",
        side_effect=AccountingSyncError("API error"),
    )
    def test_failed_sync_creates_alert(self, mock_push: object) -> None:
        sync_invoice(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "failed")
        self.assertEqual(_open_alerts(self.tenant), 1)

    @patch(
        "alerts.services.AlertService.create_or_update_sync_alert", side_effect=Exception("boom")
    )
    @patch(
        "orders.services.providers.moneybird.push_invoice",
        side_effect=AccountingSyncError("API error"),
    )
    def test_alert_failure_does_not_break_sync(self, mock_push: object, mock_alert: object) -> None:
        # Mag niet raisen ondanks de kapotte alert-laag.
        sync_invoice(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "failed")

    @patch(
        "orders.services.providers.moneybird.push_invoice",
        side_effect=requests.Timeout("read timed out"),
    )
    def test_timeout_marks_failed_and_creates_alert(self, mock_push: object) -> None:
        # Netwerk-timeout viel voorheen stil in de bare except (status bleef pending).
        sync_invoice(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "failed")
        self.assertEqual(self.invoice.accounting_external_id, "")
        self.assertEqual(_open_alerts(self.tenant), 1)

    @patch(
        "orders.services.providers.moneybird.push_invoice",
        side_effect=ValueError("boom"),
    )
    def test_unexpected_error_marks_failed_and_creates_alert(self, mock_push: object) -> None:
        # Programmeerfout valt niet meer stil; markeert failed + zet het belletje.
        sync_invoice(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "failed")
        self.assertEqual(_open_alerts(self.tenant), 1)
