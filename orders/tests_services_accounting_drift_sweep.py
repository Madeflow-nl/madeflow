"""Tests voor de sweep-volgorde en de budgetverdeling van de drift-controle.

Afgesplitst van ``tests_services_accounting_drift.py`` (size-backstop). Dekt de
prod-bevinding van 26-07-2026: het call-plafond ging volledig naar de dagomzet,
waardoor facturen structureel ongecontroleerd bleven, en de selectie liep op
datum in plaats van op wat het langst niet gecontroleerd was.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.management import call_command

from core.test_base import MadeFlowTestCase
from orders.models import AccountingDriftFinding, Invoice, RecordType
from orders.services.accounting_drift import (
    STATUS_AMOUNT_MISMATCH,
    STATUS_OK,
    STATUS_UNCHECKED,
    check_daily_revenue_drift,
    estimate_drift_calls,
    split_call_budget,
)
from orders.tests_services_accounting_drift import (
    _CHECKED_AT,
    _REQ,
    DriftTestBase,
    _make_finding,
)


class SplitCallBudgetTests(MadeFlowTestCase):
    """`split_call_budget` verdeelt het plafond zonder een van beide uit te hongeren."""

    def test_everything_fits_gives_each_its_own_count(self) -> None:
        self.assertEqual(split_call_budget(30, 40, 100), (30, 40))

    def test_hungry_first_leaves_room_for_second(self) -> None:
        # De KRS-situatie: 123 dagomzetten wilden alle 100 calls, 41 facturen kregen niets.
        self.assertEqual(split_call_budget(123, 41, 100), (59, 41))

    def test_both_oversized_split_evenly(self) -> None:
        self.assertEqual(split_call_budget(200, 200, 100), (50, 50))

    def test_hungry_second_gets_the_rest(self) -> None:
        self.assertEqual(split_call_budget(10, 200, 100), (10, 90))

    def test_zero_budget_gives_nothing(self) -> None:
        self.assertEqual(split_call_budget(5, 5, 0), (0, 0))


class DriftSweepOrderTests(DriftTestBase):
    """De sweep controleert eerst wat het meest om controle vraagt."""

    @patch(_REQ)
    def test_open_problem_is_checked_before_a_fresh_record(self, mock_req: MagicMock) -> None:
        probleem = self._make_synced(
            record_date=date(2026, 4, 20), total="10.00", external_id="doc-oud"
        )
        self._make_synced(record_date=date(2026, 5, 1), total="20.00", external_id="doc-nieuw")
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=probleem.pk,
            status=STATUS_AMOUNT_MISMATCH,
            expected="10.00",
            booked="10.01",
        )
        mock_req.side_effect = self._route(docs_by_id={"doc-oud": "10.00", "doc-nieuw": "20.00"})

        result = check_daily_revenue_drift(self.config, max_calls=1)

        checked = [r for r in result.records if r.status != STATUS_UNCHECKED]
        self.assertEqual([r.record_id for r in checked], [probleem.pk])

    @patch(_REQ)
    def test_never_checked_beats_earlier_checked(self, mock_req: MagicMock) -> None:
        eerder = self._make_synced(
            record_date=date(2026, 5, 1), total="10.00", external_id="doc-eerder"
        )
        nieuw = self._make_synced(
            record_date=date(2026, 4, 20), total="20.00", external_id="doc-nieuw"
        )
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=eerder.pk,
            status=STATUS_OK,
        )
        mock_req.side_effect = self._route(docs_by_id={"doc-eerder": "10.00", "doc-nieuw": "20.00"})

        result = check_daily_revenue_drift(self.config, max_calls=1)

        checked = [r for r in result.records if r.status != STATUS_UNCHECKED]
        self.assertEqual([r.record_id for r in checked], [nieuw.pk])

    @patch(_REQ)
    def test_sweep_rotates_to_the_longest_unchecked(self, mock_req: MagicMock) -> None:
        vroeg = self._make_synced(
            record_date=date(2026, 5, 1), total="10.00", external_id="doc-vroeg"
        )
        laat = self._make_synced(
            record_date=date(2026, 5, 2), total="20.00", external_id="doc-laat"
        )
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=vroeg.pk,
            status=STATUS_OK,
        )
        AccountingDriftFinding.objects.create(
            tenant=self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=laat.pk,
            record_date=date(2026, 5, 2),
            status=STATUS_OK,
            checked_at=_CHECKED_AT + timedelta(days=1),
        )
        mock_req.side_effect = self._route(docs_by_id={"doc-vroeg": "10.00", "doc-laat": "20.00"})

        result = check_daily_revenue_drift(self.config, max_calls=1)

        checked = [r for r in result.records if r.status != STATUS_UNCHECKED]
        self.assertEqual([r.record_id for r in checked], [vroeg.pk])


class DriftCommandBudgetTests(DriftTestBase):
    """Het command verdeelt het plafond, zodat facturen niet uithongeren."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = False
        self.tenant.save(update_fields=["is_demo"])

    def _make_synced_invoice(self, *, number: str, total: str, external_id: str) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 5, 1),
            due_date=date(2026, 5, 1),
            total_excl_vat=Decimal(total),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal(total),
            accounting_sync_status="synced",
            accounting_external_id=external_id,
        )

    @patch("orders.services.accounting_drift.DEFAULT_MAX_CALLS", 2)
    @patch(_REQ)
    def test_invoice_is_checked_even_with_many_daily_revenues(self, mock_req: MagicMock) -> None:
        for i in range(5):
            self._make_synced(
                record_date=date(2026, 5, 1) + timedelta(days=i),
                total="10.00",
                external_id=f"doc-{i}",
            )
        self._make_synced_invoice(number="MF-2026-0001", total="121.00", external_id="inv-a")

        def fake(method: str, url: str, headers: Any, json_data: Any = None) -> MagicMock:
            if "/inv-a.json" in url:
                return MagicMock(
                    status_code=200, json=lambda: {"id": "x", "total_price_incl_tax": "121.00"}
                )
            return self._doc_response("10.00")

        mock_req.side_effect = fake

        call_command("check_accounting_drift", "--tenant", self.tenant.slug, stdout=StringIO())

        factuur_findings = AccountingDriftFinding.objects.filter(
            tenant=self.tenant, record_type=RecordType.INVOICE
        )
        self.assertEqual(factuur_findings.count(), 1)
        self.assertEqual(factuur_findings.first().status, STATUS_OK)  # type: ignore[union-attr]


class CountDriftCandidatesTests(DriftTestBase):
    """`estimate_drift_calls` telt dezelfde bron als de checks zelf, zonder API-calls."""

    @patch(_REQ)
    def test_counts_daily_revenues_and_invoices_in_window(self, mock_req: MagicMock) -> None:
        self._make_synced(record_date=date(2026, 5, 1), total="10.00", external_id="doc-1")
        self._make_synced(record_date=date(2026, 5, 2), total="20.00", external_id="doc-2")
        # Buiten het venster: telt niet mee.
        self._make_synced(record_date=date(2026, 2, 1), total="30.00", external_id="doc-oud")
        Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0009",
            invoice_date=date(2026, 5, 1),
            due_date=date(2026, 5, 1),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("100.00"),
            accounting_sync_status="synced",
            accounting_external_id="inv-a",
        )

        # Niet-numerieke id's: één call per record, dus gelijk aan het aantal records.
        self.assertEqual(estimate_drift_calls(self.config), (2, 1))
        mock_req.assert_not_called()


class DriftSweepRotationTests(DriftTestBase):
    """Een record dat onder het plafond viel, staat de volgende run vooraan."""

    @patch(_REQ)
    def test_unchecked_record_outranks_an_already_verified_one(self, mock_req: MagicMock) -> None:
        # Vorige run: doc-a kreeg een uitkomst, doc-b viel onder het plafond. Beide
        # findings dragen dezelfde checked_at (de run-tijd), dus alleen de status
        # onderscheidt ze.
        verified = self._make_synced(
            record_date=date(2026, 5, 2), total="10.00", external_id="doc-a"
        )
        onder_plafond = self._make_synced(
            record_date=date(2026, 5, 1), total="20.00", external_id="doc-b"
        )
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=verified.pk,
            status=STATUS_OK,
        )
        _make_finding(
            self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=onder_plafond.pk,
            status=STATUS_UNCHECKED,
        )
        mock_req.side_effect = self._route(docs_by_id={"doc-a": "10.00", "doc-b": "20.00"})

        result = check_daily_revenue_drift(self.config, max_calls=1)

        checked = [r for r in result.records if r.status != STATUS_UNCHECKED]
        self.assertEqual([r.record_id for r in checked], [onder_plafond.pk])
