"""Tests: drift-teruglees kiest per documenttype (COMMIT_10, ADR-0014).

Memoriaal = debet-som vs abs(totaal) (bestaand, zie tests_services_accounting_drift);
externe factuur = getekend ``total_price_incl_tax`` vs ``total_incl_vat``.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest.mock import MagicMock, patch

from orders.models import DailyRevenue
from orders.services.accounting_drift import (
    STATUS_AMOUNT_MISMATCH,
    STATUS_MISSING,
    STATUS_OK,
    check_daily_revenue_drift,
)
from orders.tests_services_accounting_drift import DriftTestBase

_EXT_REQ = "orders.services.providers.moneybird_daily_revenue._request_with_retry"
_EXT_HEADERS = "orders.services.providers.moneybird_daily_revenue._get_headers"


def _invoice(total: str) -> MagicMock:
    return MagicMock(status_code=200, json=lambda: {"id": "ext", "total_price_incl_tax": total})


@patch(_EXT_HEADERS, return_value={})
class ExternalInvoiceDriftTests(DriftTestBase):
    def _external(self, total: str, external_id: str = "ext-1", **extra: Any) -> DailyRevenue:
        record = self._make_synced(
            record_date=date(2026, 5, 1), total=total, external_id=external_id
        )
        DailyRevenue.objects.filter(pk=record.pk).update(
            accounting_document_type="external_invoice", **extra
        )
        record.refresh_from_db()
        return record

    @patch(_EXT_REQ)
    def test_matching_total_is_ok(self, mock_req: MagicMock, _h: MagicMock) -> None:
        self._external("109.00")
        mock_req.return_value = _invoice("109.0")
        result = check_daily_revenue_drift(self.config)
        self.assertEqual(result.count(STATUS_OK), 1)

    @patch(_EXT_REQ)
    def test_negative_correction_compares_signed(self, mock_req: MagicMock, _h: MagicMock) -> None:
        self._external("-10.90", is_correction=True)
        mock_req.return_value = _invoice("-10.9")
        self.assertEqual(check_daily_revenue_drift(self.config).count(STATUS_OK), 1)
        mock_req.return_value = _invoice("10.9")
        self.assertEqual(check_daily_revenue_drift(self.config).count(STATUS_AMOUNT_MISMATCH), 1)

    @patch(_EXT_REQ)
    def test_changed_total_is_a_mismatch(self, mock_req: MagicMock, _h: MagicMock) -> None:
        self._external("109.00")
        mock_req.return_value = _invoice("108.99")
        self.assertEqual(check_daily_revenue_drift(self.config).count(STATUS_AMOUNT_MISMATCH), 1)

    @patch(_EXT_REQ)
    def test_deleted_invoice_is_missing(self, mock_req: MagicMock, _h: MagicMock) -> None:
        self._external("109.00")
        mock_req.side_effect = [
            MagicMock(status_code=404, text="nf"),
            MagicMock(status_code=200, json=lambda: []),
        ]
        self.assertEqual(check_daily_revenue_drift(self.config).count(STATUS_MISSING), 1)

    @patch("orders.services.providers.moneybird._request_with_retry")
    @patch(_EXT_REQ)
    def test_journal_record_keeps_old_path(
        self, ext_req: MagicMock, mb_req: MagicMock, _h: MagicMock
    ) -> None:
        self._make_synced(record_date=date(2026, 5, 1), total="50.00", external_id="doc-a")
        mb_req.side_effect = self._route(docs_by_id={"doc-a": "50.00"})
        self.assertEqual(check_daily_revenue_drift(self.config).count(STATUS_OK), 1)
        ext_req.assert_not_called()
