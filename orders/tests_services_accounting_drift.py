"""Tests voor de dagomzet-drift-controleur (Blok A, COMMIT_1).

Moneybird gemockt via ``@patch`` op ``_request_with_retry``; tijd bevroren via
``FrozenTimeMixin`` (wo 2026-05-06), zodat het 60-dagen-venster deterministisch is.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from core.models import AckScope, ReconciliationAck
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import (
    AccountingConfig,
    AccountingDriftFinding,
    DailyRevenue,
    Invoice,
    RecordType,
)
from orders.services.accounting_drift import (
    DEFAULT_MAX_CALLS,
    STATUS_AMOUNT_MISMATCH,
    STATUS_MISSING,
    STATUS_OK,
    STATUS_UNCHECKED,
    DriftRunResult,
    RecordDrift,
    check_daily_revenue_drift,
    check_invoice_drift,
    drift_findings_for_screen,
    persist_drift_findings,
    summarize_drift_for_alert,
    summarize_drift_from_findings,
)

_REQ = "orders.services.providers.moneybird._request_with_retry"
_CHECK = "orders.services.accounting_drift.check_daily_revenue_drift"


class DriftTestBase(FrozenTimeMixin, TwoTenantTestCase):
    """Gekoppelde Moneybird-tenant + helpers voor gesyncte dagomzet-records."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test-token",
                "refresh_token": "test-refresh",
                "expires_at": 9999999999,
                "administration_id": "123456",
            },
        )

    def _make_synced(
        self,
        *,
        record_date: date,
        total: str,
        external_id: str,
        tenant: Any = None,
    ) -> DailyRevenue:
        return DailyRevenue.objects.create(
            tenant=tenant or self.tenant,
            date=record_date,
            total_incl_vat=Decimal(total),
            accounting_sync_status="synced",
            accounting_external_id=external_id,
        )

    def _doc_response(self, debit: str) -> MagicMock:
        """Moneybird GET-by-id respons met één debet-regel."""
        return MagicMock(
            status_code=200,
            json=lambda: {
                "id": "doc",
                "general_journal_document_entries": [{"debit": debit, "credit": "0"}],
            },
        )

    def _route(
        self,
        *,
        docs_by_id: dict[str, str] | None = None,
        ref_list: list[dict[str, str]] | None = None,
    ) -> Callable[..., MagicMock]:
        """Side-effect die op de URL routeert: GET-by-id of referentie-lookup."""
        docs = docs_by_id or {}

        def fake(method: str, url: str, headers: Any, json_data: Any = None) -> MagicMock:
            if "?filter=period" in url:  # referentie-lookup geeft een lijst terug
                return MagicMock(status_code=200, json=lambda: list(ref_list or []))
            for doc_id, debit in docs.items():
                if f"/{doc_id}.json" in url:
                    return self._doc_response(debit)
            return MagicMock(status_code=404, text="not found")

        return fake


class DriftHappyTests(DriftTestBase):
    @patch(_REQ)
    def test_two_synced_records_all_ok(self, mock_req: MagicMock) -> None:
        self._make_synced(record_date=date(2026, 4, 20), total="50.00", external_id="doc-b")
        self._make_synced(record_date=date(2026, 5, 1), total="109.00", external_id="doc-a")
        mock_req.side_effect = self._route(docs_by_id={"doc-a": "109.00", "doc-b": "50.00"})

        result = check_daily_revenue_drift(self.config)

        self.assertTrue(result.supported)
        self.assertFalse(result.skipped)
        self.assertEqual(result.count(STATUS_OK), 2)
        self.assertEqual(result.count(STATUS_AMOUNT_MISMATCH), 0)
        self.assertEqual(result.api_calls, 2)  # 1 GET-by-id per record
        self.assertEqual(result.unchecked_over_cap, 0)


class DriftMismatchTests(DriftTestBase):
    @patch(_REQ)
    def test_booking_total_differs_yields_amount_mismatch(self, mock_req: MagicMock) -> None:
        self._make_synced(record_date=date(2026, 5, 1), total="109.00", external_id="doc-a")
        # Boeking bestaat maar is in Moneybird gewijzigd naar 100,00.
        mock_req.side_effect = self._route(docs_by_id={"doc-a": "100.00"})

        result = check_daily_revenue_drift(self.config)

        self.assertEqual(result.count(STATUS_AMOUNT_MISMATCH), 1)
        drift = result.records[0]
        self.assertEqual(drift.status, STATUS_AMOUNT_MISMATCH)
        self.assertEqual(drift.expected_total, Decimal("109.00"))
        self.assertEqual(drift.booked_total, Decimal("100.00"))

    @patch(_REQ)
    def test_negative_correction_matches_on_magnitude(self, mock_req: MagicMock) -> None:
        # Negatieve correctie: total_incl_vat -25,00 -> boeking debet-zijde = 25,00.
        self._make_synced(record_date=date(2026, 5, 1), total="-25.00", external_id="doc-c")
        mock_req.side_effect = self._route(docs_by_id={"doc-c": "25.00"})

        result = check_daily_revenue_drift(self.config)

        self.assertEqual(result.count(STATUS_OK), 1)


class DriftMissingTests(DriftTestBase):
    @patch(_REQ)
    def test_deleted_booking_yields_missing(self, mock_req: MagicMock) -> None:
        self._make_synced(record_date=date(2026, 5, 1), total="109.00", external_id="doc-a")
        # GET-by-id -> 404 (geen match), referentie-lookup -> lege lijst.
        mock_req.side_effect = self._route(docs_by_id={}, ref_list=[])

        result = check_daily_revenue_drift(self.config)

        self.assertEqual(result.count(STATUS_MISSING), 1)
        self.assertEqual(result.api_calls, 2)  # GET-by-id + referentie-lookup


class DriftFailClosedTests(DriftTestBase):
    @patch(_REQ)
    def test_no_credentials_skips_tenant_without_api_calls(self, mock_req: MagicMock) -> None:
        self._make_synced(record_date=date(2026, 5, 1), total="109.00", external_id="doc-a")
        self.config.credentials = {}
        self.config.save(update_fields=["credentials"])

        result = check_daily_revenue_drift(self.config)

        self.assertTrue(result.skipped)
        self.assertIn("credentials", result.skip_reason.lower())
        self.assertEqual(result.records, [])
        mock_req.assert_not_called()

    @patch(_REQ)
    def test_unsupported_provider_is_explicit(self, mock_req: MagicMock) -> None:
        self.config.provider = "exact"
        self.config.save(update_fields=["provider"])

        result = check_daily_revenue_drift(self.config)

        self.assertFalse(result.supported)
        self.assertIn("niet ondersteund", result.skip_reason)
        mock_req.assert_not_called()


class DriftTenantIsolationTests(DriftTestBase):
    @patch(_REQ)
    def test_other_tenant_records_never_checked(self, mock_req: MagicMock) -> None:
        mine = self._make_synced(record_date=date(2026, 5, 1), total="109.00", external_id="doc-a")
        theirs = self._make_synced(
            record_date=date(2026, 5, 1),
            total="500.00",
            external_id="other-doc",
            tenant=self.other_tenant,
        )
        mock_req.side_effect = self._route(docs_by_id={"doc-a": "109.00"})

        result = check_daily_revenue_drift(self.config)

        checked_ids = {r.record_id for r in result.records}
        self.assertEqual(checked_ids, {mine.pk})
        self.assertNotIn(theirs.pk, checked_ids)
        # Geen enkele API-call mag de boeking van tenant B opvragen.
        for call in mock_req.call_args_list:
            self.assertNotIn("other-doc", call.args[1])


class DriftCapTests(DriftTestBase):
    @patch(_REQ)
    def test_cap_marks_remainder_unchecked(self, mock_req: MagicMock) -> None:
        self._make_synced(record_date=date(2026, 4, 20), total="10.00", external_id="doc-1")
        self._make_synced(record_date=date(2026, 5, 1), total="20.00", external_id="doc-2")
        mock_req.side_effect = self._route(docs_by_id={"doc-1": "10.00", "doc-2": "20.00"})

        result = check_daily_revenue_drift(self.config, max_calls=1)

        self.assertEqual(result.count(STATUS_OK), 1)
        self.assertEqual(result.count(STATUS_UNCHECKED), 1)
        self.assertEqual(result.unchecked_over_cap, 1)
        self.assertEqual(mock_req.call_count, 1)  # geen call-storm voorbij het plafond


class DriftWindowTests(DriftTestBase):
    @patch(_REQ)
    def test_record_older_than_window_is_excluded(self, mock_req: MagicMock) -> None:
        inside = self._make_synced(
            record_date=date(2026, 5, 1), total="109.00", external_id="doc-in"
        )
        # 2026-02-01 ligt > 60 dagen voor de bevroren 2026-05-06.
        outside = self._make_synced(
            record_date=date(2026, 2, 1), total="999.00", external_id="doc-out"
        )
        mock_req.side_effect = self._route(docs_by_id={"doc-in": "109.00"})

        result = check_daily_revenue_drift(self.config)

        checked_ids = {r.record_id for r in result.records}
        self.assertEqual(checked_ids, {inside.pk})
        self.assertNotIn(outside.pk, checked_ids)
        for call in mock_req.call_args_list:
            self.assertNotIn("doc-out", call.args[1])


# --- COMMIT_2: samenvatting voor alert, command, alert-dedup ---


def _mismatch(record_id: int, day: date, *, expected: str, booked: str) -> RecordDrift:
    return RecordDrift(
        record_id=record_id,
        record_date=day,
        status=STATUS_AMOUNT_MISMATCH,
        expected_total=Decimal(expected),
        booked_total=Decimal(booked),
    )


def _missing(record_id: int, day: date, *, expected: str) -> RecordDrift:
    return RecordDrift(
        record_id=record_id,
        record_date=day,
        status=STATUS_MISSING,
        expected_total=Decimal(expected),
    )


def _ok(record_id: int, day: date) -> RecordDrift:
    return RecordDrift(record_id=record_id, record_date=day, status=STATUS_OK)


class SummarizeDriftTests(MadeFlowTestCase):
    def test_no_problems_returns_zero_and_empty(self) -> None:
        result = DriftRunResult(provider="moneybird", records=[_ok(1, date(2026, 5, 1))])
        count, message = summarize_drift_for_alert(result)
        self.assertEqual(count, 0)
        self.assertEqual(message, "")

    def test_mismatch_and_missing_in_message(self) -> None:
        result = DriftRunResult(
            provider="moneybird",
            records=[
                _ok(1, date(2026, 5, 2)),
                _mismatch(2, date(2026, 5, 1), expected="109.00", booked="100.00"),
                _missing(3, date(2026, 4, 30), expected="50.00"),
            ],
        )
        count, message = summarize_drift_for_alert(result)
        self.assertEqual(count, 2)
        self.assertIn("01-05-2026", message)
        self.assertIn("geboekt EUR 100,00, verwacht EUR 109,00", message)
        self.assertIn("30-04-2026", message)
        self.assertIn("niet meer gevonden", message)

    def test_detail_lines_capped_with_remainder(self) -> None:
        records = [
            _missing(i, date(2026, 5, 1), expected="10.00") for i in range(1, 9)
        ]  # 8 problemen
        result = DriftRunResult(provider="moneybird", records=records)
        count, message = summarize_drift_for_alert(result)
        self.assertEqual(count, 8)
        self.assertIn("... en nog 3", message)  # 8 - ALERT_DETAIL_LIMIT (5)


class DriftCommandTests(DriftTestBase):
    """Command-orchestratie met de drift-service gemockt."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = False
        self.tenant.save(update_fields=["is_demo"])

    def _drift_result(self, *records: RecordDrift, **kwargs: Any) -> DriftRunResult:
        return DriftRunResult(provider="moneybird", records=list(records), **kwargs)

    def _open_drift_alerts(self, tenant: Any = None) -> Any:
        return Alert.objects.filter(
            tenant=tenant or self.tenant,
            alert_type="accounting_drift_detected",
            is_read=False,
        )

    def test_creates_alert_on_drift(self) -> None:
        result = self._drift_result(
            _mismatch(1, date(2026, 5, 1), expected="109.00", booked="100.00")
        )
        with patch(_CHECK, return_value=result):
            call_command("check_accounting_drift", "--tenant", self.tenant.slug, stdout=StringIO())

        alert = self._open_drift_alerts().first()
        self.assertIsNotNone(alert)
        assert alert is not None
        self.assertIn("1 boeking", alert.title)

    def test_dry_run_writes_no_alert(self) -> None:
        result = self._drift_result(
            _mismatch(1, date(2026, 5, 1), expected="109.00", booked="100.00")
        )
        out = StringIO()
        with patch(_CHECK, return_value=result):
            call_command(
                "check_accounting_drift", "--tenant", self.tenant.slug, "--dry-run", stdout=out
            )

        self.assertFalse(self._open_drift_alerts().exists())
        self.assertIn("[DRY-RUN]", out.getvalue())

    def test_uncoupled_tenant_skipped_no_service_call(self) -> None:
        self.config.is_active = False
        self.config.save(update_fields=["is_active"])
        with patch(_CHECK) as mock_check:
            call_command("check_accounting_drift", "--tenant", self.tenant.slug, stdout=StringIO())
        mock_check.assert_not_called()

    def test_exception_for_one_tenant_does_not_stop_others(self) -> None:
        # Tweede gekoppelde, non-demo tenant.
        self.other_tenant.accounting_enabled = True
        self.other_tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="moneybird",
            is_active=True,
            credentials={"access_token": "t", "administration_id": "1", "expires_at": 9999999999},
        )
        with patch(_CHECK, side_effect=RuntimeError("boom")) as mock_check:
            call_command("check_accounting_drift", stdout=StringIO(), stderr=StringIO())
        # Beide tenants geprobeerd ondanks de fout bij de eerste.
        self.assertEqual(mock_check.call_count, 2)


class DriftAlertDedupTests(MadeFlowTestCase):
    def test_persistent_drift_updates_existing_alert(self) -> None:
        AlertService.create_or_update_accounting_drift_alert(
            self.tenant, problem_count=2, message="m1"
        )
        AlertService.create_or_update_accounting_drift_alert(
            self.tenant, problem_count=3, message="m2"
        )
        alerts = Alert.objects.filter(
            tenant=self.tenant, alert_type="accounting_drift_detected", is_read=False
        )
        self.assertEqual(alerts.count(), 1)  # geen tweede alert
        self.assertIn("3 boekingen", alerts.first().title)  # type: ignore[union-attr]

    def test_resolved_drift_closes_alert(self) -> None:
        AlertService.create_or_update_accounting_drift_alert(
            self.tenant, problem_count=1, message="m"
        )
        AlertService.create_or_update_accounting_drift_alert(
            self.tenant, problem_count=0, message=""
        )
        self.assertFalse(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="accounting_drift_detected", is_read=False
            ).exists()
        )


# --- COMMIT_3: factuur-drift ---


class InvoiceDriftTests(DriftTestBase):
    """Factuur-drift via dezelfde Moneybird-mock (`_request_with_retry`)."""

    def _make_synced_invoice(
        self,
        *,
        number: str,
        invoice_date: date,
        total: str,
        external_id: str,
        tenant: Any = None,
        is_credit_note: bool = False,
    ) -> Invoice:
        return Invoice.objects.create(
            tenant=tenant or self.tenant,
            invoice_number=number,
            invoice_date=invoice_date,
            due_date=invoice_date,
            total_excl_vat=Decimal(total),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal(total),
            accounting_sync_status="synced",
            accounting_external_id=external_id,
            is_credit_note=is_credit_note,
        )

    def _invoice_response(self, total: str) -> MagicMock:
        return MagicMock(status_code=200, json=lambda: {"id": "x", "total_price_incl_tax": total})

    def _invoice_route(self, *, invoices_by_id: dict[str, str]) -> Callable[..., MagicMock]:
        def fake(method: str, url: str, headers: Any, json_data: Any = None) -> MagicMock:
            for inv_id, total in invoices_by_id.items():
                if f"/{inv_id}.json" in url:
                    return self._invoice_response(total)
            return MagicMock(status_code=404, text="not found")

        return fake

    @patch(_REQ)
    def test_invoice_ok(self, mock_req: MagicMock) -> None:
        self._make_synced_invoice(
            number="MF-2026-0001",
            invoice_date=date(2026, 5, 1),
            total="121.00",
            external_id="inv-a",
        )
        mock_req.side_effect = self._invoice_route(invoices_by_id={"inv-a": "121.00"})
        result = check_invoice_drift(self.config)
        self.assertEqual(result.count(STATUS_OK), 1)

    @patch(_REQ)
    def test_invoice_mismatch_carries_label(self, mock_req: MagicMock) -> None:
        self._make_synced_invoice(
            number="MF-2026-0002",
            invoice_date=date(2026, 5, 1),
            total="121.00",
            external_id="inv-b",
        )
        mock_req.side_effect = self._invoice_route(invoices_by_id={"inv-b": "100.00"})
        result = check_invoice_drift(self.config)
        self.assertEqual(result.count(STATUS_AMOUNT_MISMATCH), 1)
        drift = result.records[0]
        self.assertEqual(drift.booked_total, Decimal("100.00"))
        self.assertEqual(drift.label, "factuur MF-2026-0002")

    @patch(_REQ)
    def test_invoice_missing_on_404(self, mock_req: MagicMock) -> None:
        self._make_synced_invoice(
            number="MF-2026-0003",
            invoice_date=date(2026, 5, 1),
            total="121.00",
            external_id="inv-c",
        )
        mock_req.side_effect = self._invoice_route(invoices_by_id={})  # 404
        result = check_invoice_drift(self.config)
        self.assertEqual(result.count(STATUS_MISSING), 1)

    @patch(_REQ)
    def test_invoice_without_external_id_skipped_not_missing(self, mock_req: MagicMock) -> None:
        self._make_synced_invoice(
            number="MF-2026-0004", invoice_date=date(2026, 5, 1), total="50.00", external_id=""
        )
        result = check_invoice_drift(self.config)
        self.assertEqual(result.records, [])
        mock_req.assert_not_called()

    @patch(_REQ)
    def test_credit_note_excluded(self, mock_req: MagicMock) -> None:
        self._make_synced_invoice(
            number="MF-2026-C1",
            invoice_date=date(2026, 5, 1),
            total="50.00",
            external_id="cn-1",
            is_credit_note=True,
        )
        result = check_invoice_drift(self.config)
        self.assertEqual(result.records, [])
        mock_req.assert_not_called()

    @patch(_REQ)
    def test_invoice_older_than_window_excluded(self, mock_req: MagicMock) -> None:
        self._make_synced_invoice(
            number="MF-old", invoice_date=date(2026, 2, 1), total="50.00", external_id="inv-old"
        )
        result = check_invoice_drift(self.config)
        self.assertEqual(result.records, [])
        for call in mock_req.call_args_list:
            self.assertNotIn("inv-old", call.args[1])

    @patch(_REQ)
    def test_invoice_tenant_isolation(self, mock_req: MagicMock) -> None:
        mine = self._make_synced_invoice(
            number="MF-A", invoice_date=date(2026, 5, 1), total="100.00", external_id="inv-mine"
        )
        self._make_synced_invoice(
            number="MF-B",
            invoice_date=date(2026, 5, 1),
            total="999.00",
            external_id="inv-theirs",
            tenant=self.other_tenant,
        )
        mock_req.side_effect = self._invoice_route(invoices_by_id={"inv-mine": "100.00"})
        result = check_invoice_drift(self.config)
        self.assertEqual({r.record_id for r in result.records}, {mine.pk})
        for call in mock_req.call_args_list:
            self.assertNotIn("inv-theirs", call.args[1])

    @patch(_REQ)
    def test_shared_cap_exhausted_marks_invoices_unchecked(self, mock_req: MagicMock) -> None:
        # max_calls=0 simuleert een plafond dat al door de dagomzet-check is opgebruikt.
        self._make_synced_invoice(
            number="MF-x", invoice_date=date(2026, 5, 1), total="10.00", external_id="inv-x"
        )
        result = check_invoice_drift(self.config, max_calls=0)
        self.assertEqual(result.count(STATUS_UNCHECKED), 1)
        self.assertEqual(result.unchecked_over_cap, 1)
        mock_req.assert_not_called()


class InvoiceSummarizeTests(MadeFlowTestCase):
    def test_combines_dagomzet_and_invoice_with_labels(self) -> None:
        dagomzet = DriftRunResult(
            provider="moneybird",
            records=[
                RecordDrift(
                    record_id=1,
                    record_date=date(2026, 5, 1),
                    status=STATUS_MISSING,
                    expected_total=Decimal("109.00"),
                    label="dagomzet 01-05-2026",
                )
            ],
        )
        invoice = DriftRunResult(
            provider="moneybird",
            records=[
                RecordDrift(
                    record_id=2,
                    record_date=date(2026, 5, 1),
                    status=STATUS_AMOUNT_MISMATCH,
                    expected_total=Decimal("121.00"),
                    booked_total=Decimal("100.00"),
                    label="factuur MF-2026-0001",
                )
            ],
        )
        count, message = summarize_drift_for_alert(dagomzet, invoice)
        self.assertEqual(count, 2)
        self.assertIn("dagomzet 01-05-2026: niet meer gevonden", message)
        self.assertIn("factuur MF-2026-0001: geboekt EUR 100,00, verwacht EUR 121,00", message)


class DriftCommandSharedBudgetTests(DriftCommandTests):
    def test_invoice_check_gets_remaining_budget(self) -> None:
        # Dagomzet verbruikt het hele plafond -> factuur-check krijgt max_calls=0.
        dagomzet = DriftRunResult(provider="moneybird", api_calls=DEFAULT_MAX_CALLS)
        empty = DriftRunResult(provider="moneybird")
        with (
            patch(_CHECK, return_value=dagomzet),
            patch(
                "orders.services.accounting_drift.check_invoice_drift", return_value=empty
            ) as mock_invoice,
        ):
            call_command("check_accounting_drift", "--tenant", self.tenant.slug, stdout=StringIO())
        mock_invoice.assert_called_once()
        self.assertEqual(mock_invoice.call_args.kwargs["max_calls"], 0)


# --- drift-verklaren COMMIT_3: findings persisteren + ack-bewuste telling ---

_CHECKED_AT = timezone.make_aware(datetime(2026, 6, 1, 23, 0))


def _couple_moneybird(tenant: Any) -> None:
    """De Moneybird-bevindingen tellen alleen bij een Moneybird-koppeling (koude blik 6h)."""
    tenant.accounting_enabled = True
    tenant.save(update_fields=["accounting_enabled"])
    AccountingConfig.objects.create(tenant=tenant, provider="moneybird", is_active=True)


def _make_finding(
    tenant: Any,
    *,
    record_type: str,
    record_id: int,
    status: str,
    expected: str | None = None,
    booked: str | None = None,
    label: str = "",
) -> AccountingDriftFinding:
    return AccountingDriftFinding.objects.create(
        tenant=tenant,
        record_type=record_type,
        record_id=record_id,
        record_date=date(2026, 5, 1),
        label=label,
        status=status,
        expected_total=Decimal(expected) if expected is not None else None,
        booked_total=Decimal(booked) if booked is not None else None,
        checked_at=_CHECKED_AT,
    )


class DriftPersistTests(MadeFlowTestCase):
    """`persist_drift_findings` upsert per record."""

    def test_persist_upserts_per_record(self) -> None:
        empty = DriftRunResult(provider="moneybird")
        dagomzet = DriftRunResult(
            provider="moneybird",
            records=[_mismatch(1, date(2026, 5, 1), expected="109.00", booked="100.00")],
        )
        persist_drift_findings(self.tenant, daily_revenue=dagomzet, invoice=empty)

        findings = AccountingDriftFinding.objects.for_tenant(self.tenant)
        self.assertEqual(findings.count(), 1)
        self.assertEqual(findings.first().record_type, "daily_revenue")
        self.assertEqual(findings.first().status, STATUS_AMOUNT_MISMATCH)

        # Tweede run: zelfde record klopt nu -> overschrijft, geen tweede rij.
        dagomzet2 = DriftRunResult(provider="moneybird", records=[_ok(1, date(2026, 5, 1))])
        persist_drift_findings(self.tenant, daily_revenue=dagomzet2, invoice=empty)
        self.assertEqual(findings.count(), 1)
        self.assertEqual(findings.first().status, STATUS_OK)


class DriftAckAwareCountingTests(MadeFlowTestCase):
    """`summarize_drift_from_findings` weegt verklaringen (acks) mee."""

    def setUp(self) -> None:
        super().setUp()
        _couple_moneybird(self.tenant)

    def test_acked_unchanged_mismatch_not_counted(self) -> None:
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=1,
            status=STATUS_AMOUNT_MISMATCH,
            expected="109.00",
            booked="100.00",
            label="dagomzet 01-05-2026",
        )
        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_DAILY_REVENUE,
            key="1",
            accepted_value=Decimal("100.00"),
        )
        count, message = summarize_drift_from_findings(self.tenant)
        self.assertEqual(count, 0)
        self.assertEqual(message, "")

    def test_ack_on_older_amount_still_counts(self) -> None:
        """Een ack op een ouder bedrag dempt een nieuw (afwijkend) bedrag niet."""
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=1,
            status=STATUS_AMOUNT_MISMATCH,
            expected="109.00",
            booked="100.00",
            label="dagomzet 01-05-2026",
        )
        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_DAILY_REVENUE,
            key="1",
            accepted_value=Decimal("109.00"),  # ander bedrag dan het huidige booked_total
        )
        count, message = summarize_drift_from_findings(self.tenant)
        self.assertEqual(count, 1)
        self.assertIn("dagomzet 01-05-2026", message)

    def test_missing_with_ack_always_counts(self) -> None:
        """`missing` wordt nooit door een ack gedempt."""
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=2,
            status=STATUS_MISSING,
            expected="50.00",
            label="dagomzet 30-04-2026",
        )
        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_DAILY_REVENUE,
            key="2",
            accepted_value=Decimal("50.00"),
        )
        count, message = summarize_drift_from_findings(self.tenant)
        self.assertEqual(count, 1)
        self.assertIn("niet meer gevonden", message)

    def test_ack_scope_must_match_record_type(self) -> None:
        """Een ack met de verkeerde scope dempt niet; met de juiste wél."""
        _make_finding(
            self.tenant,
            record_type=RecordType.INVOICE,
            record_id=5,
            status=STATUS_AMOUNT_MISMATCH,
            expected="121.00",
            booked="100.00",
            label="factuur MF-2026-0001",
        )
        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_DAILY_REVENUE,  # verkeerde scope voor een factuur
            key="5",
            accepted_value=Decimal("100.00"),
        )
        self.assertEqual(summarize_drift_from_findings(self.tenant)[0], 1)

        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_INVOICE,  # juiste scope
            key="5",
            accepted_value=Decimal("100.00"),
        )
        self.assertEqual(summarize_drift_from_findings(self.tenant)[0], 0)

    def test_query_budget_vast_aantal(self) -> None:
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=1,
            status=STATUS_AMOUNT_MISMATCH,
            expected="109.00",
            booked="100.00",
        )
        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_DAILY_REVENUE,
            key="1",
            accepted_value=Decimal("100.00"),
        )
        # Koppeling + findings + acks, geen N+1. De koppeling zegt welk pakket telt (6h).
        with self.assertNumQueries(3):
            summarize_drift_from_findings(self.tenant)


class DriftAckCrossTenantTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        _couple_moneybird(self.other_tenant)

    def test_ack_of_tenant_a_does_not_damp_tenant_b(self) -> None:
        _make_finding(
            self.other_tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=1,
            status=STATUS_AMOUNT_MISMATCH,
            expected="109.00",
            booked="100.00",
            label="dagomzet 01-05-2026",
        )
        # Ack hoort bij tenant A (self.tenant): zelfde key + bedrag, andere tenant.
        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_DAILY_REVENUE,
            key="1",
            accepted_value=Decimal("100.00"),
        )
        self.assertEqual(summarize_drift_from_findings(self.other_tenant)[0], 1)


class DriftCommandAckTests(DriftCommandTests):
    """Command-pad: persisteert findings en telt ack-bewust uit de opslag."""

    def test_command_persists_findings(self) -> None:
        result = self._drift_result(
            _mismatch(1, date(2026, 5, 1), expected="109.00", booked="100.00")
        )
        with patch(_CHECK, return_value=result):
            call_command("check_accounting_drift", "--tenant", self.tenant.slug, stdout=StringIO())

        findings = AccountingDriftFinding.objects.for_tenant(self.tenant)
        self.assertEqual(findings.count(), 1)
        self.assertEqual(findings.first().booked_total, Decimal("100.00"))
        self.assertTrue(self._open_drift_alerts().exists())

    def test_command_alert_excludes_acked_unchanged(self) -> None:
        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_DAILY_REVENUE,
            key="1",
            accepted_value=Decimal("100.00"),
        )
        result = self._drift_result(
            _mismatch(1, date(2026, 5, 1), expected="109.00", booked="100.00")
        )
        with patch(_CHECK, return_value=result):
            call_command("check_accounting_drift", "--tenant", self.tenant.slug, stdout=StringIO())

        # Finding gepersisteerd, maar gedempt door de ack -> geen alert.
        self.assertEqual(AccountingDriftFinding.objects.for_tenant(self.tenant).count(), 1)
        self.assertFalse(self._open_drift_alerts().exists())

    def test_dry_run_persists_nothing(self) -> None:
        result = self._drift_result(
            _mismatch(1, date(2026, 5, 1), expected="109.00", booked="100.00")
        )
        with patch(_CHECK, return_value=result):
            call_command(
                "check_accounting_drift",
                "--tenant",
                self.tenant.slug,
                "--dry-run",
                stdout=StringIO(),
            )
        self.assertEqual(AccountingDriftFinding.objects.for_tenant(self.tenant).count(), 0)


class DriftFindingsForScreenTests(MadeFlowTestCase):
    """`drift_findings_for_screen` splitst open/verklaard en geeft de laatste controle-tijd."""

    def setUp(self) -> None:
        super().setUp()
        _couple_moneybird(self.tenant)

    def test_splits_open_and_verklaard(self) -> None:
        # Ongedempt afwijkend bedrag -> open.
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=1,
            status=STATUS_AMOUNT_MISMATCH,
            booked="100.00",
        )
        # Afwijkend bedrag mét gelijke ack -> verklaard.
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=2,
            status=STATUS_AMOUNT_MISMATCH,
            booked="50.00",
        )
        ReconciliationAck.objects.create(
            tenant=self.tenant,
            scope=AckScope.DRIFT_DAILY_REVENUE,
            key="2",
            accepted_value=Decimal("50.00"),
        )
        # Verdwenen -> altijd open (nooit verklaard).
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=3,
            status=STATUS_MISSING,
        )
        # Sluit aan -> in geen van beide lijsten.
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=4,
            status=STATUS_OK,
        )

        open_problems, verklaard, last_checked = drift_findings_for_screen(self.tenant)

        self.assertEqual({f.record_id for f in open_problems}, {1, 3})
        self.assertEqual({f.record_id for f in verklaard}, {2})
        self.assertEqual(last_checked, _CHECKED_AT)

    def test_query_budget_vast_aantal(self) -> None:
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=1,
            status=STATUS_AMOUNT_MISMATCH,
            booked="100.00",
        )
        # Koppeling + findings + acks, geen N+1. De koppeling zegt welk pakket telt (6h).
        with self.assertNumQueries(3):
            drift_findings_for_screen(self.tenant)
