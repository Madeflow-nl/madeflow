"""Tests voor `orders/models/drift.py::AccountingDriftFinding`.

Dekt upsert-semantiek (zelfde record overschrijft, geen duplicaat), tenant-scoping
(`for_tenant` lekt nooit cross-tenant) en de status-keuzes.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingDriftFinding, DriftStatus, RecordType

CHECKED_AT = timezone.make_aware(datetime(2026, 6, 1, 23, 0))
RECORD_DATE = date(2026, 5, 1)


class AccountingDriftFindingModelTests(MadeFlowTestCase):
    """Aanmaken, status-keuzes en de unieke constraint binnen één tenant."""

    def test_create_with_status_choice(self) -> None:
        """Een finding legt status, bedragen en label vast."""
        finding = AccountingDriftFinding.objects.create(
            tenant=self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=42,
            record_date=RECORD_DATE,
            label="dagomzet 01-05-2026",
            status=DriftStatus.AMOUNT_MISMATCH,
            expected_total=Decimal("100.00"),
            booked_total=Decimal("100.01"),
            detail="Geboekt 100.01, verwacht 100.00.",
            checked_at=CHECKED_AT,
        )
        self.assertEqual(finding.status, "amount_mismatch")
        self.assertEqual(finding.get_status_display(), "Bedrag wijkt af")
        self.assertEqual(finding.booked_total, Decimal("100.01"))

    def test_upsert_overwrites_same_record(self) -> None:
        """Zelfde (tenant, record_type, record_id) overschrijft, geen tweede rij."""
        AccountingDriftFinding.objects.update_or_create(
            tenant=self.tenant,
            record_type=RecordType.INVOICE,
            record_id=7,
            defaults={
                "record_date": RECORD_DATE,
                "status": DriftStatus.OK,
                "checked_at": CHECKED_AT,
            },
        )
        AccountingDriftFinding.objects.update_or_create(
            tenant=self.tenant,
            record_type=RecordType.INVOICE,
            record_id=7,
            defaults={
                "record_date": RECORD_DATE,
                "status": DriftStatus.MISSING,
                "checked_at": CHECKED_AT,
            },
        )
        findings = AccountingDriftFinding.objects.for_tenant(self.tenant)
        self.assertEqual(findings.count(), 1)
        self.assertEqual(findings.first().status, "missing")

    def test_duplicate_record_raises(self) -> None:
        """Tweede finding op dezelfde sleutel faalt op de constraint."""
        AccountingDriftFinding.objects.create(
            tenant=self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=42,
            record_date=RECORD_DATE,
            status=DriftStatus.OK,
            checked_at=CHECKED_AT,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            AccountingDriftFinding.objects.create(
                tenant=self.tenant,
                record_type=RecordType.DAILY_REVENUE,
                record_id=42,
                record_date=RECORD_DATE,
                status=DriftStatus.MISSING,
                checked_at=CHECKED_AT,
            )

    def test_same_record_id_different_type_allowed(self) -> None:
        """record_id 42 als dagomzet én als factuur zijn aparte findings."""
        AccountingDriftFinding.objects.create(
            tenant=self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=42,
            record_date=RECORD_DATE,
            status=DriftStatus.OK,
            checked_at=CHECKED_AT,
        )
        AccountingDriftFinding.objects.create(
            tenant=self.tenant,
            record_type=RecordType.INVOICE,
            record_id=42,
            record_date=RECORD_DATE,
            status=DriftStatus.OK,
            checked_at=CHECKED_AT,
        )
        self.assertEqual(AccountingDriftFinding.objects.for_tenant(self.tenant).count(), 2)


class AccountingDriftFindingTenantScopingTests(TwoTenantTestCase):
    """`for_tenant` geeft nooit een finding van een andere tenant terug."""

    def test_for_tenant_does_not_leak_cross_tenant(self) -> None:
        """Twee tenants met dezelfde (record_type, record_id): elk ziet alleen de eigen."""
        own = AccountingDriftFinding.objects.create(
            tenant=self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=1,
            record_date=RECORD_DATE,
            status=DriftStatus.AMOUNT_MISMATCH,
            checked_at=CHECKED_AT,
        )
        other = AccountingDriftFinding.objects.create(
            tenant=self.other_tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=1,
            record_date=RECORD_DATE,
            status=DriftStatus.MISSING,
            checked_at=CHECKED_AT,
        )

        own_findings = AccountingDriftFinding.objects.for_tenant(self.tenant)
        self.assertEqual(list(own_findings), [own])
        self.assertNotIn(other, own_findings)
        self.assertEqual(AccountingDriftFinding.objects.for_tenant(self.other_tenant).count(), 1)
