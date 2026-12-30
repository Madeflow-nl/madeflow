"""Ontvangsten van facturen naar Exact via de betaalsync, de storno en het command (12b)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from django.core.management import call_command

from core.exceptions import AccountingSyncError
from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import AccountingConfig, Invoice, InvoiceReceipt
from orders.models.invoice_receipt import RECEIPT_NUMBER_BASE
from orders.services.accounting_payment_sync import (
    books_invoice_payments,
    flag_payment_pending,
    sync_invoice_payment,
)
from orders.services.invoice_payment_confirm import reopen_invoice_after_chargeback
from orders.tests_exact_fixtures import DIVISION, attach_token_chain, with_setup
from payments.models import Payment

PUSH = "orders.services.providers.exact_payments.push_receipt"
PAID_AT = datetime(2027, 3, 20, 10, 0, tzinfo=ZoneInfo("UTC"))
SALES_ENTRY = "33333333-aaaa-4bbb-8ccc-000000000001"


class ExactReceiptSyncTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={"division": DIVISION}
        )
        attach_token_chain(self.config)
        with_setup(self.config)

    def _invoice(self, **extra: Any) -> Invoice:
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "invoice_number": "MF-2027-0412",
            "invoice_date": date(2027, 3, 14),
            "due_date": date(2027, 3, 14) + timedelta(days=14),
            "total_excl_vat": Decimal("100.00"),
            "total_vat": Decimal("9.00"),
            "total_incl_vat": Decimal("109.00"),
            "is_paid": True,
            "paid_at": PAID_AT,
            "accounting_provider": "exact",
            "accounting_sync_status": "synced",
            "accounting_external_id": SALES_ENTRY,
        }
        fields.update(extra)
        invoice = Invoice.objects.create(**fields)
        Payment.objects.create(
            invoice=invoice,
            amount=invoice.total_incl_vat,
            status="paid",
            paid_at=PAID_AT,
            mollie_payment_id=f"tr_{invoice.invoice_number}",
        )
        return invoice

    def _sync(self, invoice: Invoice) -> Invoice:
        flag_payment_pending(invoice)
        sync_invoice_payment(invoice)
        invoice.refresh_from_db()
        return invoice

    @patch(PUSH, return_value="entry-1")
    def test_betaalde_factuur_krijgt_een_ontvangst_in_exact(self, push: MagicMock) -> None:
        invoice = self._sync(self._invoice())

        push.assert_called_once()
        payload = push.call_args.args[1]
        self.assertEqual(payload["amount"], Decimal("109.00"))
        self.assertEqual(payload["group"], "mollie")
        self.assertEqual(payload["sales_entry_id"], SALES_ENTRY)
        self.assertGreaterEqual(payload["entry_number"], RECEIPT_NUMBER_BASE)
        self.assertEqual(invoice.accounting_payment_status, "synced")
        self.assertEqual(invoice.accounting_payment_external_id, "entry-1")
        receipt = InvoiceReceipt.objects.get(invoice=invoice)
        self.assertEqual(receipt.external_id, "entry-1")
        log = ActivityLog.objects.get(action="invoice_receipt_booked")
        self.assertEqual((log.target_id, log.tenant_id), (invoice.pk, self.tenant.pk))

    @patch(PUSH, return_value="entry-1")
    def test_tweede_run_boekt_niets_dubbel(self, push: MagicMock) -> None:
        invoice = self._sync(self._invoice())
        self._sync(invoice)

        push.assert_called_once()

    @patch(PUSH)
    def test_factuur_nog_niet_in_exact_wacht(self, push: MagicMock) -> None:
        invoice = self._sync(
            self._invoice(accounting_sync_status="pending", accounting_external_id="")
        )

        push.assert_not_called()
        self.assertEqual(invoice.accounting_payment_status, "pending")
        self.assertFalse(InvoiceReceipt.objects.exists())

    @patch(PUSH)
    def test_factuur_uit_een_ander_pakket_of_zelf_boeken_wordt_overgeslagen(
        self, push: MagicMock
    ) -> None:
        for number, extra in (
            ("MF-2027-0001", {"accounting_provider": "moneybird"}),
            ("MF-2027-0002", {"accounting_sync_status": "self_booked"}),
        ):
            with self.subTest(extra=extra):
                invoice = self._sync(self._invoice(invoice_number=number, **extra))
                self.assertEqual(invoice.accounting_payment_status, "skipped")
        push.assert_not_called()

    @patch(PUSH, side_effect=["entry-1", "entry-2"])
    def test_storno_boekt_de_tegenboeking(self, push: MagicMock) -> None:
        invoice = self._sync(self._invoice())

        reopen_invoice_after_chargeback(invoice)
        sync_invoice_payment(invoice)
        invoice.refresh_from_db()

        self.assertEqual(push.call_count, 2)
        storno = push.call_args.args[1]
        self.assertEqual((storno["kind"], storno["amount"]), ("chargeback", Decimal("-109.00")))
        self.assertEqual(
            (invoice.accounting_payment_status, invoice.accounting_payment_external_id),
            ("synced", "entry-2"),
        )

    @patch(PUSH)
    def test_storno_voordat_de_betaling_was_vastgelegd_boekt_niets(self, push: MagicMock) -> None:
        invoice = self._invoice()
        reopen_invoice_after_chargeback(invoice)
        sync_invoice_payment(invoice)
        invoice.refresh_from_db()

        push.assert_not_called()
        self.assertEqual(invoice.accounting_payment_status, "skipped")

    @patch(PUSH, side_effect=[AccountingSyncError("Exact zegt nee"), "entry-1"])
    def test_mislukte_boeking_wordt_bij_de_volgende_run_opnieuw_geprobeerd(
        self, push: MagicMock
    ) -> None:
        invoice = self._sync(self._invoice())
        self.assertEqual(invoice.accounting_payment_status, "failed")
        self.assertIsNone(InvoiceReceipt.objects.get().booked_at)

        sync_invoice_payment(invoice)
        invoice.refresh_from_db()

        self.assertEqual(invoice.accounting_payment_status, "synced")
        self.assertEqual(InvoiceReceipt.objects.count(), 1)

    @patch(PUSH, return_value="entry-1")
    def test_command_neemt_exact_mee_en_blijft_bij_de_eigen_bakkerij(self, push: MagicMock) -> None:
        mine = self._invoice()
        mine.mark_payment_pending()
        theirs = self._invoice(tenant=self.other_tenant, invoice_number="MF-2027-0999")
        theirs.mark_payment_pending()

        call_command("sync_accounting_payments", stdout=StringIO())

        push.assert_called_once()
        self.assertEqual(push.call_args.args[0].tenant_id, self.tenant.pk)
        theirs.refresh_from_db()
        self.assertEqual(theirs.accounting_payment_status, "pending")

    def test_welke_pakketten_betalingen_registreren(self) -> None:
        def config(name: str) -> AccountingConfig:
            return AccountingConfig(tenant=self.tenant, provider=name)

        self.assertTrue(books_invoice_payments(config("moneybird")))
        self.assertTrue(books_invoice_payments(config("exact")))
        self.assertTrue(books_invoice_payments(config("snelstart")))  # sinds 30 nov 2026
        self.assertFalse(books_invoice_payments(config("onbekend")))
