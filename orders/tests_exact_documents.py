"""Factuur-pdf als document bij de verkoopboeking in Exact (COMMIT_11)."""

from __future__ import annotations

import base64
import copy
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.files.base import ContentFile
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from core.test_utils import TempMediaMixin
from orders.models import AccountingConfig, Invoice
from orders.services.providers import exact_client as client
from orders.services.providers import exact_documents
from orders.services.providers.exact_documents import (
    PdfNotSent,
    attach_after_booking,
    attach_invoice_pdf,
)
from orders.services.providers.exact_invoices import push_invoice
from orders.tests_exact_fixtures import (
    DIVISION,
    GUID_A,
    GUID_B,
    FakeResponse,
    attach_token_chain,
    rows_as_results,
    validation_error,
    with_setup,
)
from orders.tests_exact_invoices import EXPORT

_REQ = "orders.services.providers.exact_client.requests.request"
DOC = "77777777-aaaa-4bbb-8ccc-000000000001"
PDF = b"%PDF-1.1 synthetische testfactuur"


def _created(field: str, value: str) -> FakeResponse:
    return FakeResponse(201, {"d": {field: value}})


class DocumentBase(TempMediaMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={"division": DIVISION}
        )
        attach_token_chain(self.config)
        with_setup(self.config)
        self.invoice = self._invoice(self.tenant, EXPORT["invoice_number"])

    def _invoice(self, tenant: Any, number: str, pdf: bytes | None = PDF) -> Invoice:
        today = date(2027, 3, 14)
        invoice = Invoice.objects.create(
            tenant=tenant,
            invoice_number=number,
            invoice_date=today,
            due_date=today + timedelta(days=14),
            total_excl_vat=Decimal("103.05"),
            total_vat=Decimal("9.64"),
            total_incl_vat=Decimal("112.69"),
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={"person": "Test"},
        )
        if pdf is not None:
            invoice.pdf_file.save(f"{number}.pdf", ContentFile(pdf), save=False)
            invoice.pdf_generated_at = timezone.now()
            invoice.save(update_fields=["pdf_file", "pdf_generated_at"])
        return invoice

    def _logged(self) -> list[ActivityLog]:
        return list(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="accounting_pdf_not_sent", target_id=self.invoice.pk
            )
        )


class AttachTests(DocumentBase):
    @patch(_REQ)
    def test_document_type_10_aan_de_boeking_met_de_pdf_als_bijlage(self, req: MagicMock) -> None:
        req.side_effect = [rows_as_results([]), _created("ID", DOC), _created("ID", GUID_A)]
        self.assertEqual(attach_invoice_pdf(self.config, self.invoice, GUID_B, GUID_A), DOC)
        document = req.call_args_list[1].kwargs["json"]
        self.assertEqual(
            (document["Type"], document["FinancialTransactionEntryID"], document["Account"]),
            (10, GUID_B, GUID_A),
        )
        bijlage = req.call_args_list[2].kwargs["json"]
        self.assertEqual(bijlage["Document"], DOC)
        self.assertEqual(base64.b64decode(bijlage["Attachment"]), PDF)

    @patch(_REQ)
    def test_herkansing_maakt_geen_tweede_document(self, req: MagicMock) -> None:
        req.side_effect = [rows_as_results([{"ID": DOC, "Type": 10}])]
        self.assertEqual(attach_invoice_pdf(self.config, self.invoice, GUID_B, GUID_A), DOC)
        self.assertEqual(req.call_count, 1)
        self.assertIn(f"FinancialTransactionEntryID eq guid'{GUID_B}'", req.call_args.args[1])

    @patch(_REQ)
    def test_mislukte_bijlage_ruimt_het_lege_document_op(self, req: MagicMock) -> None:
        req.side_effect = [
            rows_as_results([]),
            _created("ID", DOC),
            validation_error("Bijlage te groot"),
            FakeResponse(204, None),
        ]
        with self.assertRaises(client.ExactRejected):
            attach_invoice_pdf(self.config, self.invoice, GUID_B, GUID_A)
        self.assertEqual(req.call_args_list[3].args[0], "DELETE")
        self.assertIn(DOC, req.call_args_list[3].args[1])

    @patch(_REQ)
    def test_pdf_boven_10_mb_gaat_niet_mee(self, req: MagicMock) -> None:
        req.side_effect = [rows_as_results([])]
        with patch.object(exact_documents, "MAX_PDF_BYTES", len(PDF) - 1):
            with self.assertRaisesMessage(PdfNotSent, "10 MB"):
                attach_invoice_pdf(self.config, self.invoice, GUID_B, GUID_A)
        self.assertEqual(req.call_count, 1)  # alleen de zoekvraag, geen document

    @patch(_REQ)
    def test_zonder_pdf_geen_leeg_document(self, req: MagicMock) -> None:
        zonder = self._invoice(self.tenant, "MF-2027-0413", pdf=None)
        req.side_effect = [rows_as_results([])]
        with self.assertRaises(PdfNotSent):
            attach_invoice_pdf(self.config, zonder, GUID_B, GUID_A)
        self.assertEqual(req.call_count, 1)

    @patch(_REQ)
    def test_factuur_van_een_andere_bakkerij_gaat_nooit_mee(self, req: MagicMock) -> None:
        vreemd = self._invoice(self.other_tenant, "MF-2027-0412")
        with self.assertRaises(PdfNotSent):
            attach_invoice_pdf(self.config, vreemd, GUID_B, GUID_A)
        req.assert_not_called()


class AfterBookingTests(DocumentBase):
    @patch(_REQ)
    def test_mislukt_document_wordt_een_regel_in_het_log_niet_een_fout(
        self, req: MagicMock
    ) -> None:
        req.side_effect = [rows_as_results([]), validation_error("Geen recht op documenten")]
        attach_after_booking(self.config, self.invoice.invoice_number, GUID_B, GUID_A)
        regels = self._logged()
        self.assertEqual(len(regels), 1)
        self.assertIn("pdf niet meegestuurd", regels[0].changes["reden"])

    @patch(_REQ)
    def test_zoekt_alleen_in_de_eigen_bakkerij(self, req: MagicMock) -> None:
        self._invoice(self.other_tenant, "MF-2027-9999")
        attach_after_booking(self.config, "MF-2027-9999", GUID_B, GUID_A)
        req.assert_not_called()

    @patch(_REQ)
    def test_boeking_slaagt_ook_als_het_document_mislukt(self, req: MagicMock) -> None:
        req.side_effect = [
            rows_as_results([{"ID": GUID_A}]),
            FakeResponse(201, {"d": {"EntryID": GUID_B, "EntryNumber": 27000412}}),
            rows_as_results([]),
            validation_error("Geen recht op documenten"),
        ]
        self.assertEqual(push_invoice(self.config, copy.deepcopy(EXPORT)), GUID_B)
        self.assertEqual(len(self._logged()), 1)
