"""Tests voor de zichtbaarheid van boekhoud-sync-fouten op de factuur-detailpagina.

De foutreden komt uit de meest recente `AccountingSyncLog` en gaat door een
vertaallaag (bekend patroon -> NL-zin, onbekend -> rauwe fallback). Read-side,
geen nieuw model-veld.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.models import AccountingSyncLog, Invoice
from orders.services.accounting_sync_errors import get_latest_sync_error, humanize_sync_error

LIMIT_ERROR = '402 {"error":"creating sales invoices is limited","symbolic":{"administration":"limit_reached"}}'


def _make_failed_invoice(tenant: Tenant, number: str, *, status: str = "failed") -> Invoice:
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


def _add_log(
    invoice: Invoice, error_message: str, *, when: datetime, status: str = "failed"
) -> None:
    log = AccountingSyncLog.objects.create(
        invoice=invoice, status=status, error_message=error_message, provider="moneybird"
    )
    # timestamp is auto_now_add; overschrijf expliciet voor deterministische volgorde.
    AccountingSyncLog.objects.filter(pk=log.pk).update(timestamp=timezone.make_aware(when))


class HumanizeSyncErrorTests(TwoTenantTestCase):
    """De vertaallaag: bekend patroon -> NL-zin, onbekend -> rauwe fallback."""

    def test_known_limit_pattern_translated(self) -> None:
        result = humanize_sync_error(LIMIT_ERROR)
        self.assertIn("abonnement", result)
        self.assertNotIn("limit_reached", result)

    def test_unknown_pattern_returns_raw(self) -> None:
        raw = "Of onbekende technische fout 12345"
        self.assertEqual(humanize_sync_error(raw), raw)


class GetLatestSyncErrorTests(TwoTenantTestCase):
    """De read-laag: meest recente log wint, geen log -> None, tenant-veilig."""

    def test_latest_log_wins(self) -> None:
        invoice = _make_failed_invoice(self.tenant, "MF-2026-0001")
        _add_log(invoice, "oude fout", when=datetime(2026, 6, 1, 9, 0))
        _add_log(invoice, LIMIT_ERROR, when=datetime(2026, 6, 1, 12, 0))
        result = get_latest_sync_error(invoice)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertIn("abonnement", result)

    def test_no_log_returns_none(self) -> None:
        invoice = _make_failed_invoice(self.tenant, "MF-2026-0002")
        self.assertIsNone(get_latest_sync_error(invoice))

    def test_tenant_isolation(self) -> None:
        mine = _make_failed_invoice(self.tenant, "MF-2026-0003")
        _add_log(mine, "mijn fout", when=datetime(2026, 6, 1, 9, 0))
        other = _make_failed_invoice(self.other_tenant, "OT-2026-0001")
        _add_log(other, "andermans fout", when=datetime(2026, 6, 1, 10, 0))

        self.assertEqual(get_latest_sync_error(mine), "mijn fout")
        self.assertEqual(get_latest_sync_error(other), "andermans fout")


class InvoiceDetailContextTests(TwoTenantTestCase):
    """De view zet de (vertaalde) reden in de context bij een gefaalde sync."""

    def _get_context(self, invoice: Invoice) -> Any:
        url = reverse("orders:invoice_detail", args=[invoice.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.context["accounting_sync_error"]

    def test_failed_invoice_shows_translated_reason(self) -> None:
        invoice = _make_failed_invoice(self.tenant, "MF-2026-0010")
        _add_log(invoice, LIMIT_ERROR, when=datetime(2026, 6, 1, 12, 0))
        reason = self._get_context(invoice)
        self.assertIsNotNone(reason)
        self.assertIn("abonnement", reason)

    def test_failed_invoice_without_log_shows_generic(self) -> None:
        invoice = _make_failed_invoice(self.tenant, "MF-2026-0011")
        reason = self._get_context(invoice)
        self.assertIsNotNone(reason)
        self.assertIn("niet beschikbaar", reason)

    def test_synced_invoice_has_no_reason(self) -> None:
        invoice = _make_failed_invoice(self.tenant, "MF-2026-0012", status="synced")
        self.assertIsNone(self._get_context(invoice))
