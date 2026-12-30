"""Mollie-terugstorting van een creditfactuur als betaling in Moneybird (COMMIT_10)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, Invoice
from orders.services.accounting_payment_sync import sync_invoice_payment
from orders.services.credit_refund_service import mark_credit_refunded
from payments.models import Payment, Refund
from payments.refund_service import RefundService

PUSH = "orders.services.providers.moneybird.push_payment"


class MoneybirdCreditRefundPaymentTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.is_demo = False
        self.tenant.mollie_api_key = "test_mb_credit"
        self.tenant.save(update_fields=["accounting_enabled", "is_demo", "mollie_api_key"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"ledger_accounts_mapping": {"1300": "mb-ledger-mollie"}},
        )
        self.original = self._invoice("MF-2026-0001", is_paid=True, accounting_external_id="mb-1")
        self.credit = self._invoice(
            "CN-2026-0001",
            is_credit_note=True,
            credit_for=self.original,
            total_incl_vat=Decimal("-4.50"),
            accounting_external_id="mb-cn-1",
        )
        self.payment = Payment.objects.create(
            invoice=self.original,
            amount=Decimal("22.00"),
            status="paid",
            mollie_payment_id="tr_mb_credit",
            paid_at=timezone.now(),
        )

    def _invoice(self, number: str, **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": number,
            "tenant": self.tenant,
            "invoice_date": date(2026, 10, 1),
            "due_date": date(2026, 10, 15),
            "total_excl_vat": Decimal("20.18"),
            "total_vat": Decimal("1.82"),
            "total_incl_vat": Decimal("22.00"),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _mollie_refunded(self) -> Refund:
        refund = Refund.objects.create(
            payment=self.payment,
            amount=Decimal("4.50"),
            credit_note=self.credit,
            status=Refund.STATUS_PENDING,
            mollie_refund_id="re_mb_credit",
        )
        with patch("payments.refund_service.MollieClient", return_value=MagicMock()):
            service = RefundService(tenant=self.tenant)
        refund.status = Refund.STATUS_REFUNDED
        refund.save(update_fields=["status"])
        with self.captureOnCommitCallbacks(execute=True):
            service._apply_status_change(refund, Refund.STATUS_PENDING, Refund.STATUS_REFUNDED)
        return refund

    def test_mollie_route_registreert_negatieve_betaling(self) -> None:
        self._mollie_refunded()
        self.credit.refresh_from_db()
        self.assertEqual(self.credit.accounting_payment_status, "pending")
        with patch(PUSH, return_value="mb-pay-1") as push:
            sync_invoice_payment(self.credit)
            sync_invoice_payment(self.credit)  # tweede keer: idempotent
        push.assert_called_once()
        kwargs = push.call_args.kwargs
        self.assertEqual(kwargs["external_invoice_id"], "mb-cn-1")
        self.assertEqual(kwargs["transaction_identifier"], "re_mb_credit")
        self.assertEqual(kwargs["price"], "-4.50")
        self.assertEqual(kwargs["ledger_account_id"], "mb-ledger-mollie")
        self.credit.refresh_from_db()
        self.assertEqual(self.credit.accounting_payment_status, "synced")
        self.assertEqual(self.credit.accounting_payment_external_id, "mb-pay-1")

    def test_zelf_overgemaakt_pusht_niets(self) -> None:
        mark_credit_refunded(self.credit, actor=self.user)
        self.credit.refresh_from_db()
        self.assertNotEqual(self.credit.accounting_payment_status, "pending")
        with patch(PUSH) as push:
            sync_invoice_payment(self.credit)
        push.assert_not_called()

    def test_creditfactuur_nog_niet_in_moneybird_wacht(self) -> None:
        Invoice.objects.filter(pk=self.credit.pk).update(accounting_external_id="")
        self._mollie_refunded()
        self.credit.refresh_from_db()
        with patch(PUSH) as push:
            sync_invoice_payment(self.credit)
        push.assert_not_called()
        self.credit.refresh_from_db()
        self.assertEqual(self.credit.accounting_payment_status, "pending")

    def test_zonder_moneybird_geen_vlag(self) -> None:
        self.config.is_active = False
        self.config.save(update_fields=["is_active"])
        self._mollie_refunded()
        self.credit.refresh_from_db()
        self.assertNotEqual(self.credit.accounting_payment_status, "pending")

    def test_moneybird_fout_wordt_failed_met_retry(self) -> None:
        from core.exceptions import AccountingSyncError

        self._mollie_refunded()
        self.credit.refresh_from_db()
        with patch(PUSH, side_effect=AccountingSyncError("Moneybird zegt nee")):
            sync_invoice_payment(self.credit)
        self.credit.refresh_from_db()
        self.assertEqual(self.credit.accounting_payment_status, "failed")
