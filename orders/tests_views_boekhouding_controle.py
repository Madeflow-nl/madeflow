"""Tests voor het Boekhouding-controle-scherm (`orders/views_boekhouding_controle.py`)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from core.models import ReconciliationAck, TenantStaff
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingDriftFinding, DriftStatus, RecordType

_CHECKED_AT = timezone.make_aware(datetime(2026, 6, 1, 23, 0))
_URL = reverse("orders:boekhouding_controle")


class BoekhoudingControleViewTests(MadeFlowTestCase):
    def _couple(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"access_token": "t", "administration_id": "1", "expires_at": 9999999999},
        )

    def _finding(
        self, *, record_id: int, status: str, booked: str | None = "100.00"
    ) -> AccountingDriftFinding:
        return AccountingDriftFinding.objects.create(
            tenant=self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=record_id,
            record_date=date(2026, 5, 1),
            label="dagomzet 01-05-2026",
            status=status,
            expected_total=Decimal("109.00"),
            booked_total=Decimal(booked) if booked is not None else None,
            checked_at=_CHECKED_AT,
        )

    def test_not_coupled_shows_state_a(self) -> None:
        resp = self.client.get(_URL)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Koppel Moneybird")

    def test_open_mismatch_shows_button(self) -> None:
        self._couple()
        self._finding(record_id=1, status=DriftStatus.AMOUNT_MISMATCH)
        resp = self.client.get(_URL)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "dagomzet 01-05-2026")
        self.assertContains(resp, "Dit klopt")

    def test_only_ok_shows_green(self) -> None:
        self._couple()
        self._finding(record_id=1, status=DriftStatus.OK)
        resp = self.client.get(_URL)
        self.assertContains(resp, "Alles sluit aan")
        self.assertNotContains(resp, 'name="record_id"')  # geen verklaar-form

    def test_employee_gets_403(self) -> None:
        employee = User.objects.create_user(username="emp", password="x")
        TenantStaff.objects.create(
            user=employee, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )
        client = Client()
        client.force_login(employee)
        self.assertEqual(client.get(_URL).status_code, 403)

    def test_post_acknowledges_and_moves_to_verklaard(self) -> None:
        self._couple()
        self._finding(record_id=1, status=DriftStatus.AMOUNT_MISMATCH)

        resp = self.client.post(_URL, {"record_type": "daily_revenue", "record_id": "1"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(ReconciliationAck.objects.for_tenant(self.tenant).count(), 1)

        after = self.client.get(_URL)
        self.assertContains(after, "Eerder verklaard")
        # De regel staat niet meer in de open-lijst (geen verklaar-form meer).
        self.assertNotContains(after, 'name="record_id"')

    def test_post_invalid_finding_no_ack(self) -> None:
        self._couple()
        self._finding(record_id=1, status=DriftStatus.MISSING, booked=None)  # niet verklaarbaar

        resp = self.client.post(_URL, {"record_type": "daily_revenue", "record_id": "1"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(ReconciliationAck.objects.for_tenant(self.tenant).count(), 0)

    def test_alert_deep_links_to_screen(self) -> None:
        AlertService.create_or_update_accounting_drift_alert(
            self.tenant, problem_count=1, message="dagomzet 01-05-2026: ..."
        )
        alert = Alert.objects.filter(
            tenant=self.tenant, alert_type="accounting_drift_detected"
        ).first()
        assert alert is not None
        self.assertEqual(alert.link, "/orders/rapportage/boekhouding-controle/")
