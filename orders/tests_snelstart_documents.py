"""Factuur-pdf als document bij de verkoopboeking in SnelStart (PLAN_SNELSTART_PDF_EN_TERUGLEZEN)."""

from __future__ import annotations

import base64
import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.files.base import ContentFile
from django.utils import timezone

from core.exceptions import AccountingSyncError, InvoiceValidationError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, Invoice
from orders.services.providers import snelstart_documents as sd

VERKOOP = "558b9f23-1cef-4a47-bf33-49901b89ba68"
DOC_ID = "99b27ca0-a029-4f5b-93ba-f13e78adbb62"
PDF = b"%PDF-1.4 nep"
_PATCH = "orders.services.providers.snelstart._request_with_retry"


def _resp(status: int, body: Any = None, text: str = "") -> MagicMock:
    return MagicMock(status_code=status, json=lambda: body, text=text or str(body), headers={})


class SnelStartDocumentBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "primary_key": "pk",
                "client_key": "ck",
                "bearer_token": "bt",
                "bearer_token_expires_at": int(time.time()) + 100_000,
                "selected_admin_id": "adm-1",
            },
        )
        self.invoice = self._invoice("BAK-2026-0001")

    def _invoice(self, number: str, *, credit: bool = False, pdf: bool = True) -> Invoice:
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 11, 30),
            due_date=date(2026, 11, 30) + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            is_credit_note=credit,
            recipient_snapshot={"name": "Test Klant", "email": "test@example.com"},
        )
        if pdf:
            invoice.pdf_file.save(f"x-{number}.pdf", ContentFile(PDF), save=False)
            invoice.pdf_generated_at = timezone.now()
            invoice.save(update_fields=["pdf_file", "pdf_generated_at"])
        return invoice


class FileNameTests(SnelStartDocumentBase):
    def test_factuur_en_creditnota_zonder_geheim_achtervoegsel(self) -> None:
        self.assertEqual(sd.file_name(self.invoice), "factuur-BAK-2026-0001.pdf")
        credit = self._invoice("CN-2026-0001", credit=True)
        self.assertEqual(sd.file_name(credit), "creditfactuur-CN-2026-0001.pdf")


class AttachPdfTests(SnelStartDocumentBase):
    def test_nieuw_opzoeken_dan_toevoegen(self) -> None:
        calls = [_resp(200, []), _resp(201, {"id": DOC_ID})]
        with patch(_PATCH, side_effect=calls) as req:
            self.assertEqual(sd.attach_pdf(self.config, self.invoice, VERKOOP), DOC_ID)
        get, post = req.call_args_list
        self.assertTrue(get.args[1].endswith(f"/documenten/Verkoopboekingen/{VERKOOP}"))
        self.assertEqual(post.args[0], "POST")
        self.assertTrue(post.args[1].endswith("/documenten/Verkoopboekingen"))
        body = post.kwargs["json"]
        self.assertEqual(body["parentIdentifier"], VERKOOP)
        self.assertEqual(body["fileName"], "factuur-BAK-2026-0001.pdf")
        self.assertEqual(base64.b64decode(body["content"]), PDF)
        self.assertNotIn("parentObjectIdentifier", body)

    def test_hangt_er_al_dan_niet_nog_eens(self) -> None:
        existing = [{"id": DOC_ID, "fileName": "factuur-BAK-2026-0001.pdf"}]
        with patch(_PATCH, side_effect=[_resp(200, existing)]) as req:
            self.assertEqual(sd.attach_pdf(self.config, self.invoice, VERKOOP), DOC_ID)
        self.assertEqual(req.call_count, 1)

    def test_ander_document_telt_niet(self) -> None:
        other = [{"id": "x", "fileName": "bon-van-de-boekhouder.pdf"}]
        with patch(_PATCH, side_effect=[_resp(200, other), _resp(201, {"id": DOC_ID})]):
            self.assertEqual(sd.attach_pdf(self.config, self.invoice, VERKOOP), DOC_ID)

    def test_geen_pdf_te_maken_slaat_over_zonder_aanroep(self) -> None:
        invoice = self._invoice("BAK-2026-0002", pdf=False)
        error = InvoiceValidationError("geen gekoppelde orders")
        with (
            patch("orders.services.invoice_pdf_render.render_invoice_pdf", side_effect=error),
            patch(_PATCH) as req,
        ):
            self.assertEqual(sd.attach_pdf(self.config, invoice, VERKOOP), "")
        req.assert_not_called()

    def test_ontbrekende_pdf_wordt_gemaakt(self) -> None:
        invoice = self._invoice("BAK-2026-0003", pdf=False)
        calls = [_resp(200, []), _resp(201, {"id": DOC_ID})]
        with (
            patch("orders.services.invoice_pdf_render.render_invoice_pdf", return_value=PDF),
            patch(_PATCH, side_effect=calls) as req,
        ):
            sd.attach_pdf(self.config, invoice, VERKOOP)
        self.assertEqual(base64.b64decode(req.call_args_list[1].kwargs["json"]["content"]), PDF)
        invoice.refresh_from_db()
        self.assertTrue(invoice.has_pdf)

    def test_weigering_is_een_fout(self) -> None:
        with patch(_PATCH, side_effect=[_resp(200, []), _resp(400, None, text="")]):
            with self.assertRaisesMessage(AccountingSyncError, "pdf"):
                sd.attach_pdf(self.config, self.invoice, VERKOOP)

    def test_quotum_is_een_fout_voor_later(self) -> None:
        quota = _resp(429, None, text="Too many requests")
        with patch(_PATCH, side_effect=[quota]):
            with self.assertRaisesMessage(AccountingSyncError, "te veel aanroepen"):
                sd.attach_pdf(self.config, self.invoice, VERKOOP)

    def test_zonder_verkoopboeking_geen_aanroep(self) -> None:
        with patch(_PATCH) as req, self.assertRaises(AccountingSyncError):
            sd.attach_pdf(self.config, self.invoice, "")
        req.assert_not_called()


class ProviderPdfTests(SnelStartDocumentBase):
    """De stekker hangt de pdf aan elke verkoopboeking, ook een teruggevonden."""

    def _export(self) -> dict[str, Any]:
        return self.invoice.to_export_dict()

    def test_teruggevonden_boeking_krijgt_de_pdf(self) -> None:
        from orders.services.providers.registry import provider_for

        with (
            patch(
                "orders.services.providers.snelstart_invoices.push_invoice", return_value=VERKOOP
            ),
            patch(_PATCH, side_effect=[_resp(200, []), _resp(201, {"id": DOC_ID})]) as req,
        ):
            ref = provider_for(self.config).push_invoice(self.config, self._export())
        self.assertEqual(ref, VERKOOP)
        self.assertEqual(req.call_args_list[1].kwargs["json"]["parentIdentifier"], VERKOOP)

    def test_mislukte_pdf_is_een_fout_en_herkansing_hangt_hem_er_alsnog_aan(self) -> None:
        from orders.services.providers.registry import provider_for

        provider = provider_for(self.config)
        target = "orders.services.providers.snelstart_invoices.push_invoice"
        with patch(target, return_value=VERKOOP) as push:
            with patch(_PATCH, side_effect=[_resp(200, []), _resp(500, None, text="kapot")]):
                with self.assertRaises(AccountingSyncError):
                    provider.push_invoice(self.config, self._export())
            with patch(_PATCH, side_effect=[_resp(200, []), _resp(201, {"id": DOC_ID})]):
                self.assertEqual(provider.push_invoice(self.config, self._export()), VERKOOP)
        self.assertEqual(push.call_count, 2)  # opzoeken vóór boeken zit in push_invoice zelf

    def test_creditnota_krijgt_zijn_pdf(self) -> None:
        from orders.services.providers.registry import provider_for

        credit = self._invoice("CN-2026-0002", credit=True)
        with (
            patch(
                "orders.services.providers.snelstart_invoices.push_credit_note",
                return_value=VERKOOP,
            ),
            patch(_PATCH, side_effect=[_resp(200, []), _resp(201, {"id": DOC_ID})]) as req,
        ):
            provider_for(self.config).push_credit_note(self.config, credit.to_export_dict(), "x")
        self.assertEqual(
            req.call_args_list[1].kwargs["json"]["fileName"], "creditfactuur-CN-2026-0002.pdf"
        )

    def test_andere_bakkerij_met_zelfde_nummer_telt_niet(self) -> None:
        from orders.services.providers.registry import provider_for

        export = self._export() | {"invoice_number": "BESTAAT-NIET"}
        with (
            patch(
                "orders.services.providers.snelstart_invoices.push_invoice", return_value=VERKOOP
            ),
            patch(_PATCH) as req,
        ):
            provider_for(self.config).push_invoice(self.config, export)
        req.assert_not_called()
