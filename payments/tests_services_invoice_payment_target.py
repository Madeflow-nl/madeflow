"""Tests voor het Payment-doel: order of factuur, nooit allebei en nooit geen.

PLAN_BITCOIN_FACTUUR_BETALING COMMIT_1. De CheckConstraint is het fail-closed
vangnet op elk schrijfpad; ``payment_tenant`` is de enige plek die de keuze
tussen de twee doelen maakt.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, PickupLocation
from payments.models import Payment
from payments.payment_target import payment_tenant


class PaymentTargetConstraintTests(MadeFlowTestCase):
    """Precies een van order/invoice moet gevuld zijn."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel doel", type="shop", is_active=True
        )

    def _order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="bitcoin",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            pickup_date=date(2026, 8, 1),
            pickup_location=self.location,
        )

    def _invoice(self, number: str = "MF-2026-0001") -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 7, 1),
            due_date=date(2026, 7, 15),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
        )

    def test_payment_op_alleen_factuur_mag(self) -> None:
        payment = Payment.objects.create(
            invoice=self._invoice(),
            amount=Decimal("109.00"),
            status="pending",
            method="bitcoin",
        )
        payment.refresh_from_db()
        self.assertIsNone(payment.order)
        self.assertIsNotNone(payment.invoice)

    def test_payment_op_alleen_order_mag(self) -> None:
        payment = Payment.objects.create(
            order=self._order(),
            amount=Decimal("12.50"),
            status="pending",
        )
        payment.refresh_from_db()
        self.assertIsNone(payment.invoice)
        self.assertIsNotNone(payment.order)

    def test_payment_zonder_doel_weigert(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            Payment.objects.create(amount=Decimal("5.00"), status="pending")

    def test_payment_met_order_en_factuur_weigert(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            Payment.objects.create(
                order=self._order(),
                invoice=self._invoice(),
                amount=Decimal("12.50"),
                status="pending",
            )

    def test_factuur_kent_haar_betalingen_via_related_name(self) -> None:
        invoice = self._invoice()
        Payment.objects.create(invoice=invoice, amount=Decimal("109.00"), status="pending")
        Payment.objects.create(invoice=invoice, amount=Decimal("109.00"), status="failed")
        self.assertEqual(invoice.payments.count(), 2)


class PaymentTenantResolutionTests(MadeFlowTestCase):
    """``payment_tenant`` haalt de tenant uit het gevulde doel, fail-closed."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel tenant", type="shop", is_active=True
        )

    def test_tenant_uit_order(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            pickup_date=date(2026, 8, 1),
            pickup_location=self.location,
        )
        payment = Payment.objects.create(order=order, amount=Decimal("12.50"), status="pending")
        self.assertEqual(payment_tenant(payment), self.tenant)

    def test_tenant_uit_factuur(self) -> None:
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0009",
            invoice_date=date(2026, 7, 1),
            due_date=date(2026, 7, 15),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("50.00"),
        )
        payment = Payment.objects.create(invoice=invoice, amount=Decimal("50.00"), status="pending")
        self.assertEqual(payment_tenant(payment), self.tenant)

    def test_zonder_doel_raise_in_plaats_van_stille_none(self) -> None:
        """Kan door de constraint niet in de DB staan; los object mag niet stil doorglippen."""
        payment = Payment(amount=Decimal("5.00"), status="pending")
        with self.assertRaises(ValueError):
            payment_tenant(payment)
