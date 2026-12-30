"""Tests voor het reset_accounting_sync management command.

Het command zet uitsluitend het sync-spoor van facturen terug (external_id leeg,
status pending, attempts 0) voor een schone re-sync. Scoped op tenant, dry-run
default, en raakt geen inhoudelijke factuurvelden of het betaal-spoor.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from typing import Any

from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.models import Invoice

SYNCED_AT = timezone.make_aware(datetime(2026, 6, 1, 10, 0))


def _make_synced_invoice(
    tenant: Tenant,
    number: str,
    *,
    status: str = "synced",
    external_id: str = "ext-dead-1",
    attempts: int = 1,
    is_paid: bool = False,
    synced_at: Any = SYNCED_AT,
) -> Invoice:
    return Invoice.objects.create(
        tenant=tenant,
        invoice_number=number,
        invoice_date=date(2026, 6, 1),
        due_date=date(2026, 6, 15),
        total_excl_vat=Decimal("100.00"),
        total_vat=Decimal("9.00"),
        total_incl_vat=Decimal("109.00"),
        is_paid=is_paid,
        accounting_sync_status=status,
        accounting_external_id=external_id,
        accounting_sync_attempts=attempts,
        accounting_synced_at=synced_at,
    )


def _run(**kwargs: Any) -> str:
    out = StringIO()
    call_command("reset_accounting_sync", stdout=out, **kwargs)
    return out.getvalue()


class ResetAccountingSyncTests(TwoTenantTestCase):
    """Reset-gedrag: apply, dry-run, scoping, isolatie, veld-veiligheid."""

    def setUp(self) -> None:
        super().setUp()
        self.invoice = _make_synced_invoice(self.tenant, "MF-2026-0001", is_paid=True)

    def test_apply_resets_sync_trace(self) -> None:
        _run(tenant=self.tenant.slug, apply=True)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_external_id, "")
        self.assertEqual(self.invoice.accounting_sync_status, "pending")
        self.assertEqual(self.invoice.accounting_sync_attempts, 0)

    def test_apply_leaves_content_fields_untouched(self) -> None:
        _run(tenant=self.tenant.slug, apply=True)
        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)
        self.assertEqual(self.invoice.total_incl_vat, Decimal("109.00"))
        self.assertEqual(self.invoice.invoice_number, "MF-2026-0001")

    def test_dry_run_default_writes_nothing(self) -> None:
        out = _run(tenant=self.tenant.slug)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "synced")
        self.assertEqual(self.invoice.accounting_external_id, "ext-dead-1")
        self.assertIn("1", out)
        self.assertIn("dry-run", out)

    def test_tenant_required(self) -> None:
        with self.assertRaises(CommandError):
            _run(apply=True)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "synced")

    def test_unknown_tenant_errors(self) -> None:
        with self.assertRaises(CommandError):
            _run(tenant="bestaat-niet", apply=True)

    def test_synced_on_filters_by_date(self) -> None:
        other_date = _make_synced_invoice(
            self.tenant,
            "MF-2026-0002",
            external_id="ext-dead-2",
            synced_at=timezone.make_aware(datetime(2026, 5, 20, 9, 0)),
        )
        _run(tenant=self.tenant.slug, synced_on="2026-06-01", apply=True)

        self.invoice.refresh_from_db()
        other_date.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "pending")
        # Buiten de datum-scope: ongemoeid.
        self.assertEqual(other_date.accounting_sync_status, "synced")
        self.assertEqual(other_date.accounting_external_id, "ext-dead-2")

    def test_skipped_invoice_out_of_scope(self) -> None:
        skipped = _make_synced_invoice(
            self.tenant, "MF-2026-0003", status="skipped", external_id="", attempts=0
        )
        _run(tenant=self.tenant.slug, apply=True)
        skipped.refresh_from_db()
        self.assertEqual(skipped.accounting_sync_status, "skipped")

    def test_tenant_isolation(self) -> None:
        other = _make_synced_invoice(self.other_tenant, "OT-2026-0001", external_id="ext-other")
        _run(tenant=self.tenant.slug, apply=True)
        other.refresh_from_db()
        self.assertEqual(other.accounting_sync_status, "synced")
        self.assertEqual(other.accounting_external_id, "ext-other")
