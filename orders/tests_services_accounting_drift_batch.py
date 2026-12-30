"""Tests: drift-controle leest facturen en externe facturen in batches terug (drift-batch COMMIT_3).

HTTP gemockt op ``moneybird._request_with_retry`` (batch en losse GET) en op
``moneybird_daily_revenue._request_with_retry`` (referentie-terugval). Echte Moneybird-id's
zijn numeriek; alleen die gaan in de batch. De bestaande drift-tests gebruiken niet-numerieke
id's en testen daarmee ongewijzigd het losse pad.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from orders.models import DailyRevenue, Invoice
from orders.services.accounting_drift import (
    STATUS_AMOUNT_MISMATCH,
    STATUS_MISSING,
    STATUS_OK,
    STATUS_UNCHECKED,
    check_daily_revenue_drift,
    check_invoice_drift,
)
from orders.services.providers.moneybird_batch import BATCH_SIZE
from orders.tests_provider_fixtures import make_sync_document
from orders.tests_services_accounting_drift import DriftTestBase

_REQ = "orders.services.providers.moneybird._request_with_retry"
_EXT_REQ = "orders.services.providers.moneybird_daily_revenue._request_with_retry"
_EXT_HEADERS = "orders.services.providers.moneybird_daily_revenue._get_headers"


def _moneybird(
    totals: dict[str, str], *, journal_debit: str = "0", fail: bool = False
) -> Callable[..., MagicMock]:
    """Nep-Moneybird: batch geeft de bekende id's terug (omgekeerd), GET-by-id een memoriaal."""

    def fake(method: str, url: str, headers: Any, json_data: Any = None) -> MagicMock:
        if url.endswith("/synchronization.json"):
            if fail:
                return MagicMock(status_code=500, text="boom")
            docs = [
                make_sync_document(doc_id=i, total_incl_tax=totals[i])
                for i in json_data["ids"]
                if i in totals
            ]
            return MagicMock(status_code=200, json=lambda: list(reversed(docs)))
        entries = [{"debit": journal_debit, "credit": "0"}]
        return MagicMock(
            status_code=200, json=lambda: {"id": "j", "general_journal_document_entries": entries}
        )

    return fake


def _posts(mock_req: MagicMock) -> list[Any]:
    return [c for c in mock_req.call_args_list if c.args[0] == "POST"]


def _make_invoice(tenant: Any, external_id: str, total: str = "121.00") -> Invoice:
    return Invoice.objects.create(
        tenant=tenant,
        invoice_number=f"MF-{external_id}",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 1),
        total_excl_vat=Decimal(total),
        total_vat=Decimal("0.00"),
        total_incl_vat=Decimal(total),
        accounting_sync_status="synced",
        accounting_external_id=external_id,
    )


class InvoiceBatchTests(DriftTestBase):
    def _invoice(self, external_id: str, total: str = "121.00", tenant: Any = None) -> Invoice:
        return _make_invoice(tenant or self.tenant, external_id, total)

    @patch(_REQ)
    def test_dertig_facturen_een_aanvraag(self, mock_req: MagicMock) -> None:
        ids = [str(1000 + n) for n in range(30)]
        for i in ids:
            self._invoice(i)
        mock_req.side_effect = _moneybird(dict.fromkeys(ids, "121.0"))
        result = check_invoice_drift(self.config)
        self.assertEqual(result.count(STATUS_OK), 30)
        self.assertEqual((result.api_calls, mock_req.call_count), (1, 1))
        self.assertTrue(
            _posts(mock_req)[0].args[1].endswith("/sales_invoices/synchronization.json")
        )

    @patch(_REQ)
    def test_afwijking_uit_de_batch(self, mock_req: MagicMock) -> None:
        self._invoice("1001", total="121.00")
        mock_req.side_effect = _moneybird({"1001": "100.0"})
        drift = check_invoice_drift(self.config).records[0]
        self.assertEqual(drift.status, STATUS_AMOUNT_MISMATCH)
        self.assertEqual(drift.booked_total, Decimal("100.0"))

    @patch(_REQ)
    def test_niet_teruggekomen_is_direct_missing(self, mock_req: MagicMock) -> None:
        self._invoice("1001")
        mock_req.side_effect = _moneybird({})
        result = check_invoice_drift(self.config)
        self.assertEqual(result.count(STATUS_MISSING), 1)
        self.assertEqual(mock_req.call_count, 1)  # geen losse terugval voor facturen

    @patch(_REQ)
    def test_mislukte_batch_is_unchecked_nooit_ok_of_missing(self, mock_req: MagicMock) -> None:
        self._invoice("1001")
        self._invoice("1002")
        mock_req.side_effect = _moneybird({}, fail=True)
        result = check_invoice_drift(self.config)
        self.assertEqual(result.count(STATUS_UNCHECKED), 2)
        self.assertIn("500", result.records[0].detail)

    @patch(_REQ)
    def test_niet_numeriek_id_los_teruggelezen(self, mock_req: MagicMock) -> None:
        self._invoice("1001")
        self._invoice("inv-oud")

        def route(method: str, url: str, headers: Any, json_data: Any = None) -> MagicMock:
            if method == "POST":
                return _moneybird({"1001": "121.0"})(method, url, headers, json_data)
            return MagicMock(
                status_code=200, json=lambda: {"id": "inv-oud", "total_price_incl_tax": "121.0"}
            )

        mock_req.side_effect = route
        result = check_invoice_drift(self.config)
        self.assertEqual(result.count(STATUS_OK), 2)
        self.assertEqual(_posts(mock_req)[0].args[3], {"ids": ["1001"]})
        self.assertEqual(result.api_calls, 2)

    @patch(_REQ)
    def test_plafond_laat_rest_unchecked(self, mock_req: MagicMock) -> None:
        ids = [str(1000 + n) for n in range(BATCH_SIZE + 5)]
        for i in ids:
            self._invoice(i)
        mock_req.side_effect = _moneybird(dict.fromkeys(ids, "121.0"))
        result = check_invoice_drift(self.config, max_calls=1)
        self.assertEqual(result.count(STATUS_OK), BATCH_SIZE)
        self.assertEqual(result.unchecked_over_cap, 5)
        self.assertEqual(result.api_calls, 1)

    @patch(_REQ)
    def test_plafond_nul_doet_geen_aanvraag(self, mock_req: MagicMock) -> None:
        self._invoice("1001")
        result = check_invoice_drift(self.config, max_calls=0)
        self.assertEqual(result.unchecked_over_cap, 1)
        mock_req.assert_not_called()

    @patch(_REQ)
    def test_ander_tenant_id_nooit_in_de_batch(self, mock_req: MagicMock) -> None:
        mine = self._invoice("1001")
        self._invoice("2002", tenant=self.other_tenant)
        mock_req.side_effect = _moneybird({"1001": "121.0", "2002": "999.0"})
        result = check_invoice_drift(self.config)
        self.assertEqual({r.record_id for r in result.records}, {mine.pk})
        self.assertEqual(_posts(mock_req)[0].args[3], {"ids": ["1001"]})


@patch(_EXT_HEADERS, return_value={})
class DailyRevenueBatchTests(DriftTestBase):
    def _external(self, external_id: str, total: str, day: int = 1) -> DailyRevenue:
        record = self._make_synced(
            record_date=date(2026, 5, day), total=total, external_id=external_id
        )
        DailyRevenue.objects.filter(pk=record.pk).update(
            accounting_document_type="external_invoice"
        )
        record.refresh_from_db()
        return record

    @patch(_EXT_REQ)
    @patch(_REQ)
    def test_externe_correctie_getekend_uit_de_batch(
        self, mock_req: MagicMock, ext_req: MagicMock, _h: MagicMock
    ) -> None:
        self._external("3001", "-10.90")
        mock_req.side_effect = _moneybird({"3001": "-10.9"})
        result = check_daily_revenue_drift(self.config)
        self.assertEqual(result.count(STATUS_OK), 1)
        self.assertEqual(result.api_calls, 1)
        ext_req.assert_not_called()

    @patch(_EXT_REQ)
    @patch(_REQ)
    def test_externe_niet_teruggekomen_eerst_referentie_dan_missing(
        self, mock_req: MagicMock, ext_req: MagicMock, _h: MagicMock
    ) -> None:
        self._external("3001", "109.00")
        mock_req.side_effect = _moneybird({})
        ext_req.return_value = MagicMock(status_code=200, json=lambda: [])
        result = check_daily_revenue_drift(self.config)
        self.assertEqual(result.count(STATUS_MISSING), 1)
        self.assertEqual(ext_req.call_count, 1)
        self.assertIn(
            "filter=period", ext_req.call_args.args[1]
        )  # meteen de referentie, geen GET-by-id
        self.assertEqual(result.api_calls, 2)

    @patch(_EXT_REQ)
    @patch(_REQ)
    def test_memoriaal_blijft_per_record_buiten_de_batch(
        self, mock_req: MagicMock, ext_req: MagicMock, _h: MagicMock
    ) -> None:
        self._make_synced(record_date=date(2026, 5, 2), total="50.00", external_id="4001")
        self._external("3001", "109.00")
        mock_req.side_effect = _moneybird({"3001": "109.0"}, journal_debit="50.00")
        result = check_daily_revenue_drift(self.config)
        self.assertEqual(result.count(STATUS_OK), 2)
        posts = _posts(mock_req)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0].args[3], {"ids": ["3001"]})
        self.assertTrue(posts[0].args[1].endswith("/external_sales_invoices/synchronization.json"))
        self.assertEqual(result.api_calls, 2)  # 1 batch + 1 memoriaal-GET

    @patch(_EXT_REQ)
    @patch(_REQ)
    def test_mislukte_batch_raakt_memoriaal_niet(
        self, mock_req: MagicMock, ext_req: MagicMock, _h: MagicMock
    ) -> None:
        self._make_synced(record_date=date(2026, 5, 2), total="50.00", external_id="4001")
        self._external("3001", "109.00")
        mock_req.side_effect = _moneybird({}, journal_debit="50.00", fail=True)
        result = check_daily_revenue_drift(self.config)
        by_status = {r.status for r in result.records}
        self.assertEqual(by_status, {STATUS_OK, STATUS_UNCHECKED})
        ext_req.assert_not_called()  # een mislukte portie is nooit 'niet teruggekomen'


class DriftCommandBatchOutputTests(DriftTestBase):
    """COMMIT_4: de nachtuitvoer toont batch- en losse aanvragen apart."""

    @patch(_REQ)
    def test_uitvoer_toont_batch_en_los(self, mock_req: MagicMock) -> None:
        from io import StringIO

        from django.core.management import call_command

        _make_invoice(self.tenant, "1001")
        _make_invoice(self.tenant, "inv-oud")
        self._make_synced(record_date=date(2026, 5, 2), total="50.00", external_id="4001")

        def route(method: str, url: str, headers: Any, json_data: Any = None) -> MagicMock:
            if method == "POST":
                return _moneybird({"1001": "121.0"})(method, url, headers, json_data)
            if "sales_invoices/inv-oud" in url:
                return MagicMock(
                    status_code=200, json=lambda: {"id": "inv-oud", "total_price_incl_tax": "121.0"}
                )
            return _moneybird({}, journal_debit="50.00")(method, url, headers, json_data)

        mock_req.side_effect = route
        out = StringIO()
        call_command("check_accounting_drift", "--tenant", self.tenant.slug, stdout=out)
        output = out.getvalue()
        self.assertIn(
            "dagomzet: 1 ok, 0 afwijkend, 0 verdwenen, 0 niet-gecheckt (0 batch, 1 los)", output
        )
        self.assertIn(
            "factuur: 2 ok, 0 afwijkend, 0 verdwenen, 0 niet-gecheckt (1 batch, 1 los)", output
        )


@patch(_EXT_HEADERS, return_value={})
class KoudeBlikBudgetTests(DriftTestBase):
    """Koude blik 1 okt 2026: het plafond remt ook de terugval, een mislukte portie telt
    één keer, en het budget wordt op calls verdeeld."""

    def _external(self, external_id: str, day: int) -> None:
        record = self._make_synced(
            record_date=date(2026, 4, 1 + day % 28), total="10.00", external_id=external_id
        )
        DailyRevenue.objects.filter(pk=record.pk).update(
            accounting_document_type="external_invoice"
        )

    def _journals(self, n: int) -> None:
        for k in range(n):
            self._make_synced(
                record_date=date(2026, 4, 1 + k % 28), total="10.00", external_id=f"j-{k}"
            )

    @patch(_EXT_REQ)
    @patch(_REQ)
    def test_terugval_van_batch_records_stopt_bij_het_plafond(
        self, mock_req: MagicMock, ext_req: MagicMock, _h: MagicMock
    ) -> None:
        for k in range(40):
            self._external(str(5000 + k), k)
        mock_req.side_effect = _moneybird({})  # batch 200, maar niets terug
        ext_req.return_value = MagicMock(status_code=200, json=lambda: [])
        result = check_daily_revenue_drift(self.config, max_calls=5)
        self.assertEqual(mock_req.call_count + ext_req.call_count, 5)
        self.assertEqual(result.api_calls, 5)
        self.assertEqual(result.unchecked_over_cap, 36)

    @patch(_EXT_REQ)
    @patch(_REQ)
    def test_mislukte_portie_telt_een_keer(
        self, mock_req: MagicMock, ext_req: MagicMock, _h: MagicMock
    ) -> None:
        for k in range(40):
            self._external(str(5000 + k), k)
        self._journals(60)
        mock_req.side_effect = _moneybird({}, journal_debit="10.00", fail=True)
        result = check_daily_revenue_drift(self.config, max_calls=70)
        self.assertEqual(result.api_calls, 61)  # 1 batch + 60 memorialen
        self.assertEqual((result.batch_calls, result.unchecked_over_cap), (1, 0))
        self.assertEqual(result.count(STATUS_UNCHECKED), 40)
        self.assertEqual(result.count(STATUS_OK), 60)

    def test_budget_op_calls_niet_op_records(self, _h: MagicMock) -> None:
        from orders.services.accounting_drift import estimate_drift_calls, split_call_budget

        for k in range(150):
            self._external(str(5000 + k), k)
        self._journals(117)
        for k in range(32):
            _make_invoice(self.tenant, str(9000 + k))
        self.assertEqual(estimate_drift_calls(self.config), (2 + 117, 1))
        self.assertEqual(split_call_budget(119, 1, 100), (99, 1))


@patch(_EXT_HEADERS, return_value={})
class VerdwenenViaNachtrunTests(DriftTestBase):
    """Tweede koude blik 1 okt 2026: via de budgetverdeling van het command moet een
    verdwenen externe factuur ook zonder memorialen 'missing' worden."""

    @patch(_EXT_REQ)
    @patch(_REQ)
    def test_verdwenen_externe_factuur_zonder_memorialen(
        self, mock_req: MagicMock, ext_req: MagicMock, _h: MagicMock
    ) -> None:
        from io import StringIO

        from django.core.management import call_command

        from orders.models import AccountingDriftFinding

        ids = [str(5000 + k) for k in range(20)]
        for k, ext_id in enumerate(ids):
            record = self._make_synced(
                record_date=date(2026, 4, 1 + k), total="10.00", external_id=ext_id
            )
            DailyRevenue.objects.filter(pk=record.pk).update(
                accounting_document_type="external_invoice"
            )
        _make_invoice(self.tenant, "9001")
        verdwenen = ids[0]
        totals = {i: "10.0" for i in ids if i != verdwenen}
        totals["9001"] = "121.0"
        mock_req.side_effect = _moneybird(totals)
        ext_req.return_value = MagicMock(status_code=200, json=lambda: [])

        call_command("check_accounting_drift", "--tenant", self.tenant.slug, stdout=StringIO())

        finding = AccountingDriftFinding.objects.for_tenant(self.tenant).get(
            record_type="daily_revenue",
            record_id=DailyRevenue.objects.get(accounting_external_id=verdwenen).pk,
        )
        self.assertEqual(finding.status, STATUS_MISSING)
        self.assertEqual(ext_req.call_count, 1)  # de referentie-terugval kreeg ruimte
