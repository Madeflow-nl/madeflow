"""Tests voor `orders/services/drift_ack.py::acknowledge_drift_finding`."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from core.models import ActivityLog, ReconciliationAck, Tenant
from core.test_base import TwoTenantTestCase
from orders.models import AccountingDriftFinding, DriftStatus, RecordType
from orders.services.accounting_drift import ack_value_for
from orders.services.drift_ack import acknowledge_drift_finding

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


class AcknowledgeDriftFindingTests(TwoTenantTestCase):
    def test_acknowledges_amount_mismatch(self) -> None:
        _finding(self.tenant, record_id=1, status=DriftStatus.AMOUNT_MISMATCH)
        ack = acknowledge_drift_finding(self.tenant, "daily_revenue", 1, user=self.user)
        self.assertEqual(ack.scope, "drift_daily_revenue")
        self.assertEqual(ack.key, "1")
        self.assertEqual(ack.accepted_value, Decimal("100.00"))  # = huidige booked_total
        self.assertEqual(ack.created_by, self.user)

    def test_logs_activity(self) -> None:
        _finding(self.tenant, record_id=1, status=DriftStatus.AMOUNT_MISMATCH)
        acknowledge_drift_finding(self.tenant, "daily_revenue", 1, user=self.user)

        entry = ActivityLog.objects.for_tenant(self.tenant).filter(action="drift_verklaard").first()
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.target_type, "daily_revenue")
        self.assertEqual(entry.target_id, 1)
        self.assertEqual(entry.target_label, "dagomzet 01-05-2026")

    def test_rejects_missing(self) -> None:
        _finding(self.tenant, record_id=1, status=DriftStatus.MISSING, booked=None)
        with self.assertRaises(ValidationError):
            acknowledge_drift_finding(self.tenant, "daily_revenue", 1, user=self.user)
        self.assertEqual(ReconciliationAck.objects.for_tenant(self.tenant).count(), 0)

    def test_rejects_ok(self) -> None:
        _finding(self.tenant, record_id=1, status=DriftStatus.OK)
        with self.assertRaises(ValidationError):
            acknowledge_drift_finding(self.tenant, "daily_revenue", 1, user=self.user)

    def test_rejects_other_tenant(self) -> None:
        _finding(self.other_tenant, record_id=1, status=DriftStatus.AMOUNT_MISMATCH)
        with self.assertRaises(ValidationError):
            acknowledge_drift_finding(self.tenant, "daily_revenue", 1, user=self.user)
        self.assertEqual(ReconciliationAck.objects.for_tenant(self.other_tenant).count(), 0)

    def test_idempotent_second_ack_updates(self) -> None:
        finding = _finding(self.tenant, record_id=1, status=DriftStatus.AMOUNT_MISMATCH)
        acknowledge_drift_finding(self.tenant, "daily_revenue", 1, user=self.user)

        # Bedrag verandert; opnieuw verklaren werkt dezelfde ack bij (geen duplicaat).
        finding.booked_total = Decimal("105.00")
        finding.save(update_fields=["booked_total"])
        acknowledge_drift_finding(self.tenant, "daily_revenue", 1, user=self.user)

        acks = ReconciliationAck.objects.for_tenant(self.tenant)
        self.assertEqual(acks.count(), 1)
        self.assertEqual(acks.first().accepted_value, Decimal("105.00"))


class AcknowledgeEindtoetsTests(TwoTenantTestCase):
    """De eindtoets legt het verschil vast, niet het groeiende maandtotaal (prod okt 2026)."""

    def _eindtoets(self, *, expected: str | None) -> None:
        AccountingDriftFinding.objects.create(
            tenant=self.tenant,
            record_type=RecordType.VAT_REPORT,
            record_id=202610,
            record_date=date(2026, 10, 1),
            label="btw-controle oktober 2026",
            status=DriftStatus.AMOUNT_MISMATCH,
            expected_total=Decimal(expected) if expected is not None else None,
            booked_total=Decimal("552.00"),
            checked_at=_CHECKED_AT,
        )

    def test_legt_verschil_vast(self) -> None:
        self._eindtoets(expected="554.15")
        ack = acknowledge_drift_finding(self.tenant, "vat_report", 202610, user=self.user)
        self.assertEqual(ack.scope, "drift_vat_report")
        self.assertEqual(ack.accepted_value, Decimal("-2.15"))

    def test_weigert_zonder_verwacht_bedrag(self) -> None:
        self._eindtoets(expected=None)
        with self.assertRaises(ValidationError):
            acknowledge_drift_finding(self.tenant, "vat_report", 202610, user=self.user)
        self.assertEqual(ReconciliationAck.objects.for_tenant(self.tenant).count(), 0)


class AckValueForTests(TwoTenantTestCase):
    """``ack_value_for``: geboekt bedrag voor dagomzet/factuur, verschil voor de eindtoets."""

    def _finding(
        self, record_type: str, *, booked: str | None, expected: str | None
    ) -> AccountingDriftFinding:
        return AccountingDriftFinding(
            tenant=self.tenant,
            record_type=record_type,
            record_id=1,
            record_date=date(2026, 10, 1),
            status=DriftStatus.AMOUNT_MISMATCH,
            expected_total=Decimal(expected) if expected is not None else None,
            booked_total=Decimal(booked) if booked is not None else None,
            checked_at=_CHECKED_AT,
        )

    def test_dagomzet_en_factuur_geboekt_bedrag(self) -> None:
        for record_type in (RecordType.DAILY_REVENUE, RecordType.INVOICE):
            finding = self._finding(record_type, booked="100.00", expected="109.00")
            self.assertEqual(ack_value_for(finding), Decimal("100.00"))

    def test_eindtoets_verschil(self) -> None:
        for record_type in (RecordType.VAT_REPORT, RecordType.UNCATEGORIZED):
            finding = self._finding(record_type, booked="552.00", expected="554.15")
            self.assertEqual(ack_value_for(finding), Decimal("-2.15"))

    def test_none_als_bedrag_ontbreekt(self) -> None:
        self.assertIsNone(
            ack_value_for(self._finding(RecordType.INVOICE, booked=None, expected="1"))
        )
        self.assertIsNone(
            ack_value_for(self._finding(RecordType.VAT_REPORT, booked="1", expected=None))
        )
