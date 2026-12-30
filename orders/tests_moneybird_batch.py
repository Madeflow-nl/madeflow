"""Tests: Moneybird-documenten in batches teruglezen via synchronization (drift-batch COMMIT_2, module moneybird_batch).

HTTP gemockt op ``_request_with_retry``; documentvorm uit de spike van 1 okt 2026
(``make_sync_document``).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.providers.moneybird_batch import BATCH_SIZE, fetch_documents_by_ids
from orders.tests_provider_fixtures import make_sync_document

_REQ = "orders.services.providers.moneybird._request_with_retry"
_HEADERS = "orders.services.providers.moneybird._get_headers"


def _ok(docs: list[dict[str, Any]]) -> MagicMock:
    return MagicMock(status_code=200, json=lambda: docs)


def _echo(method: str, url: str, headers: dict[str, str], json_data: dict[str, Any]) -> MagicMock:
    """Moneybird-gedrag uit de spike: elk gevraagd id terug, in omgekeerde volgorde."""
    docs = [make_sync_document(doc_id=i, total_incl_tax="10.0") for i in json_data["ids"]]
    return _ok(list(reversed(docs)))


@patch(_HEADERS, return_value={"Authorization": "Bearer t"})
class FetchDocumentsByIdsTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"access_token": "t", "administration_id": "123", "expires_at": 9999999999},
        )

    def test_geen_ids_geen_call(self, _h: MagicMock) -> None:
        with patch(_REQ) as req:
            result = fetch_documents_by_ids(self.config, "sales_invoices", [])
        req.assert_not_called()
        self.assertEqual((result.documents, result.calls), ({}, 0))

    def test_100_ids_is_een_call_101_is_twee(self, _h: MagicMock) -> None:
        ids = [str(n) for n in range(1, BATCH_SIZE + 2)]
        with patch(_REQ, side_effect=_echo) as req:
            result = fetch_documents_by_ids(self.config, "sales_invoices", ids[:BATCH_SIZE])
            self.assertEqual(result.calls, 1)
            result = fetch_documents_by_ids(self.config, "sales_invoices", ids)
        self.assertEqual(result.calls, 2)
        self.assertEqual(req.call_args_list[-1].args[3], {"ids": [ids[-1]]})
        self.assertEqual(len(result.documents), BATCH_SIZE + 1)

    def test_alleen_post_op_synchronization(self, _h: MagicMock) -> None:
        with patch(_REQ, side_effect=_echo) as req:
            fetch_documents_by_ids(self.config, "external_sales_invoices", ["1", "2"])
        method, url = req.call_args.args[:2]
        self.assertEqual(method, "POST")
        self.assertTrue(url.endswith("/123/external_sales_invoices/synchronization.json"), url)

    def test_omgekeerde_volgorde_koppelt_op_id(self, _h: MagicMock) -> None:
        docs = [
            make_sync_document(doc_id="2", total_incl_tax="-2.0"),
            make_sync_document(doc_id="1", total_incl_tax="33.9"),
        ]
        with patch(_REQ, return_value=_ok(docs)):
            result = fetch_documents_by_ids(self.config, "sales_invoices", ["1", "2"])
        self.assertEqual(result.documents["1"]["total_price_incl_tax"], "33.9")
        self.assertEqual(result.documents["2"]["total_price_incl_tax"], "-2.0")

    def test_onbekend_id_valt_stil_weg(self, _h: MagicMock) -> None:
        docs = [make_sync_document(doc_id="1", total_incl_tax="1.0")]
        with patch(_REQ, return_value=_ok(docs)):
            result = fetch_documents_by_ids(self.config, "sales_invoices", ["1", "999"])
        self.assertEqual(set(result.documents), {"1"})
        self.assertEqual(result.failed, {})

    def test_niet_numeriek_id_gaat_niet_mee(self, _h: MagicMock) -> None:
        with patch(_REQ, side_effect=_echo) as req:
            result = fetch_documents_by_ids(self.config, "sales_invoices", ["1", "a b", ""])
        self.assertEqual(req.call_args.args[3], {"ids": ["1"]})
        self.assertEqual(result.skipped, {"a b", ""})
        self.assertEqual(set(result.documents), {"1"})

    def test_niet_gevraagd_id_wordt_genegeerd(self, _h: MagicMock) -> None:
        # Misbruik: een document van een id dat we niet vroegen (andere tenant, of een
        # Moneybird-fout) mag nooit aan een record gekoppeld raken.
        docs = [
            make_sync_document(doc_id="1", total_incl_tax="1.0"),
            make_sync_document(doc_id="777", total_incl_tax="9.0"),
        ]
        with patch(_REQ, return_value=_ok(docs)):
            result = fetch_documents_by_ids(self.config, "sales_invoices", ["1"])
        self.assertEqual(set(result.documents), {"1"})

    def test_fout_of_onverwachte_vorm_maakt_portie_failed(self, _h: MagicMock) -> None:
        for resp in (
            MagicMock(status_code=500, text="boom"),
            MagicMock(status_code=200, json=lambda: {"error": "x"}),
            MagicMock(status_code=200, json=lambda: [{"geen": "id"}]),
        ):
            with self.subTest(resp=resp), patch(_REQ, return_value=resp):
                result = fetch_documents_by_ids(self.config, "sales_invoices", ["1", "2"])
                self.assertEqual(result.documents, {})
                self.assertEqual(set(result.failed), {"1", "2"})
                self.assertEqual(result.calls, 1)

    def test_rate_limit_na_retry_maakt_portie_failed(self, _h: MagicMock) -> None:
        err = AccountingSyncError("Moneybird rate limit na retry (429). Probeer later opnieuw.")
        with patch(_REQ, side_effect=err):
            result = fetch_documents_by_ids(self.config, "sales_invoices", ["1"])
        self.assertIn("429", result.failed["1"])

    def test_gedeeltelijke_fout_houdt_eerste_portie(self, _h: MagicMock) -> None:
        ids = [str(n) for n in range(1, BATCH_SIZE + 6)]
        calls = {"n": 0}

        def eerste_ok_tweede_fout(*args: Any) -> MagicMock:
            calls["n"] += 1
            if calls["n"] == 1:
                return _echo(*args)
            return MagicMock(status_code=500, text="boom")

        with patch(_REQ, side_effect=eerste_ok_tweede_fout):
            result = fetch_documents_by_ids(self.config, "sales_invoices", ids)
        self.assertEqual(len(result.documents), BATCH_SIZE)
        self.assertEqual(set(result.failed), set(ids[BATCH_SIZE:]))
        self.assertEqual(result.calls, 2)

    def test_dubbele_ids_een_keer_gevraagd(self, _h: MagicMock) -> None:
        with patch(_REQ, side_effect=_echo) as req:
            fetch_documents_by_ids(self.config, "sales_invoices", ["1", "1", "2"])
        self.assertEqual(req.call_args.args[3], {"ids": ["1", "2"]})


class FetchDocumentsFailClosedTests(MadeFlowTestCase):
    def test_onbekende_soort_geen_call(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )
        with patch(_REQ) as req, self.assertRaises(ValueError):
            fetch_documents_by_ids(config, "general_journal_documents", ["1"])
        req.assert_not_called()

    def test_zonder_credentials_geen_call(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )
        with patch(_REQ) as req, self.assertRaises(AccountingSyncError):
            fetch_documents_by_ids(config, "sales_invoices", ["1"])
        req.assert_not_called()
