"""Storno van een incasso in Moneybird: negatieve betaling, nooit dubbel, daarna een nieuwe."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from core.exceptions import AccountingSyncError
from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import AccountingConfig, Invoice, InvoiceReceipt
from orders.services.accounting_payment_sync import flag_payment_pending, sync_invoice_payment
from orders.services.invoice_payment_confirm import (
    confirm_invoice_paid_from_mandate,
    reopen_invoice_after_chargeback,
)
from orders.services.moneybird_chargeback import charged_back_refs, reverse_payment
from payments.models import Payment

PUSH = "orders.services.providers.moneybird.push_payment"
PAID_AT = datetime(2026, 11, 3, 10, 0, tzinfo=ZoneInfo("UTC"))


class MoneybirdChargebackTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"ledger_accounts_mapping": {"1300": "ledger-tussen"}},
        )

    def _invoice(self, **extra: Any) -> Invoice:
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "invoice_number": "MF-2026-0101",
            "invoice_date": date(2026, 11, 2),
            "due_date": date(2026, 11, 16),
            "total_excl_vat": Decimal("100.00"),
            "total_vat": Decimal("9.00"),
            "total_incl_vat": Decimal("109.00"),
            "is_paid": True,
            "paid_at": PAID_AT,
            "accounting_external_id": "mb-inv-1",
        }
        fields.update(extra)
        return Invoice.objects.create(**fields)

    def _incasso(self, invoice: Invoice, ref: str, paid_at: datetime = PAID_AT) -> None:
        Payment.objects.create(
            invoice=invoice,
            amount=invoice.total_incl_vat,
            status="paid",
            paid_at=paid_at,
            mollie_payment_id=ref,
        )

    def _registered(self, push: MagicMock) -> Invoice:
        """Een incasso-factuur waarvan de betaling al in Moneybird staat."""
        invoice = self._invoice()
        self._incasso(invoice, "tr_1")
        push.return_value = "mb-pay-1"
        flag_payment_pending(invoice)
        sync_invoice_payment(invoice)
        invoice.refresh_from_db()
        self.assertEqual(invoice.accounting_payment_external_id, "mb-pay-1")
        push.reset_mock()
        return invoice

    def _charge_back(self, invoice: Invoice) -> Invoice:
        reopen_invoice_after_chargeback(invoice)
        sync_invoice_payment(invoice)
        invoice.refresh_from_db()
        return invoice

    @patch(PUSH)
    def test_storno_wordt_een_negatieve_betaling_op_de_tussenrekening(
        self, push: MagicMock
    ) -> None:
        invoice = self._registered(push)
        push.return_value = "mb-storno-1"

        invoice = self._charge_back(invoice)

        push.assert_called_once()
        kwargs = push.call_args.kwargs
        self.assertEqual(kwargs["external_invoice_id"], "mb-inv-1")
        self.assertEqual(kwargs["transaction_identifier"], "tr_1")
        self.assertEqual(kwargs["price"], "-109.00")
        self.assertEqual(kwargs["ledger_account_id"], "ledger-tussen")
        self.assertEqual(
            (invoice.accounting_payment_status, invoice.accounting_payment_external_id),
            ("synced", "mb-storno-1"),
        )
        self.assertEqual(charged_back_refs(invoice), frozenset({"tr_1"}))
        log = ActivityLog.objects.get(action="invoice_chargeback_booked")
        self.assertEqual((log.target_id, log.tenant_id), (invoice.pk, self.tenant.pk))

    @patch(PUSH)
    def test_tweede_run_na_de_storno_boekt_niets(self, push: MagicMock) -> None:
        invoice = self._charge_back(self._registered(push))
        push.reset_mock()

        sync_invoice_payment(invoice)

        push.assert_not_called()

    @patch(PUSH)
    def test_storno_zonder_geregistreerde_betaling_boekt_niets(self, push: MagicMock) -> None:
        invoice = self._invoice()
        self._incasso(invoice, "tr_1")

        invoice = self._charge_back(invoice)

        push.assert_not_called()
        self.assertEqual(invoice.accounting_payment_status, "skipped")

    @patch(PUSH)
    def test_nieuwe_incasso_na_storno_registreert_het_nieuwe_kenmerk(self, push: MagicMock) -> None:
        invoice = self._charge_back(self._registered(push))
        self._incasso(invoice, "tr_2", paid_at=PAID_AT + timedelta(days=9))
        push.reset_mock()
        push.return_value = "mb-pay-2"

        confirm_invoice_paid_from_mandate(invoice, paid_at=PAID_AT + timedelta(days=9))
        sync_invoice_payment(invoice)

        push.assert_called_once()
        self.assertEqual(push.call_args.kwargs["transaction_identifier"], "tr_2")
        self.assertEqual(push.call_args.kwargs["price"], "109.00")

    @patch(PUSH)
    def test_opnieuw_betaald_zonder_ander_kenmerk_is_een_melding(self, push: MagicMock) -> None:
        invoice = self._charge_back(self._registered(push))
        push.reset_mock()

        confirm_invoice_paid_from_mandate(invoice, paid_at=PAID_AT + timedelta(days=9))
        sync_invoice_payment(invoice)
        invoice.refresh_from_db()

        push.assert_not_called()
        self.assertEqual(invoice.accounting_payment_status, "failed")

    @patch(PUSH)
    def test_mislukte_storno_wordt_dezelfde_storno_opnieuw(self, push: MagicMock) -> None:
        invoice = self._registered(push)
        push.side_effect = [AccountingSyncError("Moneybird zegt nee"), "mb-storno-1"]

        invoice = self._charge_back(invoice)
        self.assertEqual(invoice.accounting_payment_status, "failed")

        reverse_payment(self.config, invoice)
        invoice.refresh_from_db()

        self.assertEqual(invoice.accounting_payment_status, "synced")
        self.assertEqual(
            InvoiceReceipt.objects.filter(invoice=invoice, kind="chargeback").count(), 1
        )
        self.assertEqual(push.call_args.kwargs["transaction_identifier"], "tr_1")
