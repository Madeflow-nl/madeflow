"""Opslag voor terugstorten van een creditfactuur: Refund.credit_note en Invoice.refunded_at."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Invoice
from payments.models import Payment, Refund


class CreditRefundModelTest(TwoTenantTestCase):
    """Velden zijn optioneel, de relatie werkt en tenants lopen niet door elkaar."""

    def _invoice(self, tenant: Any, number: str, **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": number,
            "tenant": tenant,
            "invoice_date": date(2026, 10, 1),
            "due_date": date(2026, 10, 1) + timedelta(days=14),
            "total_excl_vat": Decimal("20.18"),
            "total_vat": Decimal("1.82"),
            "total_incl_vat": Decimal("22.00"),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _paid_invoice_payment(self, invoice: Invoice) -> Payment:
        return Payment.objects.create(
            invoice=invoice,
            amount=invoice.total_incl_vat,
            status="paid",
            mollie_payment_id=f"tr_{invoice.invoice_number}",
            paid_at=timezone.now(),
        )

    def setUp(self) -> None:
        super().setUp()
        self.original = self._invoice(self.tenant, "TST-2026-0001", is_paid=True)
        self.credit = self._invoice(
            self.tenant,
            "CN-2026-0001",
            is_credit_note=True,
            credit_for=self.original,
            total_excl_vat=Decimal("-20.18"),
            total_vat=Decimal("-1.82"),
            total_incl_vat=Decimal("-22.00"),
        )
        self.payment = self._paid_invoice_payment(self.original)

    def test_velden_zijn_optioneel(self) -> None:
        refund = Refund.objects.create(payment=self.payment, amount=Decimal("5.00"))
        refund.full_clean()
        self.assertIsNone(refund.credit_note)
        self.assertIsNone(self.credit.refunded_at)

    def test_refunded_at_wordt_bewaard(self) -> None:
        moment = timezone.now()
        self.credit.refunded_at = moment
        self.credit.save(update_fields=["refunded_at"])
        self.credit.refresh_from_db()
        self.assertEqual(self.credit.refunded_at, moment)

    def test_credit_refunds_reverse_relatie(self) -> None:
        refund = Refund.objects.create(
            payment=self.payment, amount=Decimal("22.00"), credit_note=self.credit
        )
        refund.full_clean()
        self.assertEqual(list(self.credit.credit_refunds.all()), [refund])

    def test_creditfactuur_van_andere_tenant_geweigerd(self) -> None:
        other_original = self._invoice(self.other_tenant, "OTH-2026-0001", is_paid=True)
        other_credit = self._invoice(
            self.other_tenant,
            "CN-2026-0001",
            is_credit_note=True,
            credit_for=other_original,
            total_incl_vat=Decimal("-22.00"),
        )
        refund = Refund(payment=self.payment, amount=Decimal("22.00"), credit_note=other_credit)
        with self.assertRaises(ValidationError) as ctx:
            refund.full_clean()
        self.assertIn("credit_note", ctx.exception.message_dict)

    def test_gewone_factuur_als_credit_note_geweigerd(self) -> None:
        refund = Refund(payment=self.payment, amount=Decimal("22.00"), credit_note=self.original)
        with self.assertRaises(ValidationError) as ctx:
            refund.full_clean()
        self.assertIn("credit_note", ctx.exception.message_dict)
