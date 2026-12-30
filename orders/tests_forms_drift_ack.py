"""Tests voor `orders/forms.py::DriftAckForm` (buitendeur verklaar-actie)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.forms import DriftAckForm
from orders.models import AccountingDriftFinding, DriftStatus, RecordType

_CHECKED_AT = timezone.make_aware(datetime(2026, 6, 1, 23, 0))


def _finding(
    tenant: Tenant,
    *,
    record_id: int,
    status: str,
    booked: str | None = "100.00",
) -> AccountingDriftFinding:
    return AccountingDriftFinding.objects.create(
        tenant=tenant,
        record_type=RecordType.DAILY_REVENUE,
        record_id=record_id,
        record_date=date(2026, 5, 1),
        label="dagomzet 01-05-2026",
        status=status,
        expected_total=Decimal("109.00"),
        booked_total=Decimal(booked) if booked is not None else None,
        checked_at=_CHECKED_AT,
    )


class DriftAckFormTests(TwoTenantTestCase):
    def test_valid_amount_mismatch(self) -> None:
        finding = _finding(self.tenant, record_id=1, status=DriftStatus.AMOUNT_MISMATCH)
        form = DriftAckForm({"record_type": "daily_revenue", "record_id": "1"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.finding, finding)

    def test_rejects_missing(self) -> None:
        _finding(self.tenant, record_id=1, status=DriftStatus.MISSING, booked=None)
        form = DriftAckForm({"record_type": "daily_revenue", "record_id": "1"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_rejects_ok(self) -> None:
        _finding(self.tenant, record_id=1, status=DriftStatus.OK)
        form = DriftAckForm({"record_type": "daily_revenue", "record_id": "1"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_rejects_nonexistent(self) -> None:
        form = DriftAckForm(
            {"record_type": "daily_revenue", "record_id": "999"}, tenant=self.tenant
        )
        self.assertFalse(form.is_valid())

    def test_rejects_other_tenant_record(self) -> None:
        _finding(self.other_tenant, record_id=1, status=DriftStatus.AMOUNT_MISMATCH)
        form = DriftAckForm({"record_type": "daily_revenue", "record_id": "1"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
