"""Tests for customer balance annotation (outstanding_amount, overdue_invoice_count)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Invoice, Order, PickupLocation


class TestCustomerBalance(MadeFlowTestCase):
    """Tests for CustomerQuerySet.with_balance()."""

    def setUp(self) -> None:
        super().setUp()
        self.today = timezone.localdate()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
        )

    def _create_invoice(
        self,
        *,
        total: Decimal,
        is_paid: bool = False,
        is_credit_note: bool = False,
        due_date_offset: int = 30,
    ) -> Invoice:
        """Create an invoice linked to self.customer via an order."""
        inv = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=f"MF-TEST-{Invoice.objects.count() + 1:04d}",
            invoice_date=self.today,
            due_date=self.today + timedelta(days=due_date_offset),
            total_excl_vat=total,
            total_vat=Decimal("0"),
            total_incl_vat=total,
            is_paid=is_paid,
            is_credit_note=is_credit_note,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number=f"ORD-{Order.objects.count() + 1:04d}",
            order_date=timezone.now(),
            total=abs(total),
            invoice=inv,
            pickup_location=self.location,
        )
        return inv

    # ── Balance correctness ──────────────────────────────────────────

    def test_balance_single_unpaid_invoice(self) -> None:
        """Single unpaid invoice → outstanding = invoice total."""
        self._create_invoice(total=Decimal("100.00"))
        qs = Customer.objects.filter(pk=self.customer.pk).with_balance(self.tenant)
        c = qs.get()
        self.assertEqual(c.outstanding_amount, Decimal("100.00"))

    def test_balance_zero_when_all_paid(self) -> None:
        """All invoices paid → outstanding = 0."""
        self._create_invoice(total=Decimal("100.00"), is_paid=True)
        qs = Customer.objects.filter(pk=self.customer.pk).with_balance(self.tenant)
        c = qs.get()
        self.assertEqual(c.outstanding_amount, Decimal("0"))

    def test_balance_with_credit_note(self) -> None:
        """Invoice 100 + credit -25 → outstanding = 75."""
        self._create_invoice(total=Decimal("100.00"))
        self._create_invoice(total=Decimal("-25.00"), is_credit_note=True)
        qs = Customer.objects.filter(pk=self.customer.pk).with_balance(self.tenant)
        c = qs.get()
        self.assertEqual(c.outstanding_amount, Decimal("75.00"))

    def test_balance_mix_paid_and_unpaid(self) -> None:
        """Paid invoices excluded from outstanding."""
        self._create_invoice(total=Decimal("200.00"), is_paid=True)
        self._create_invoice(total=Decimal("50.00"))
        qs = Customer.objects.filter(pk=self.customer.pk).with_balance(self.tenant)
        c = qs.get()
        self.assertEqual(c.outstanding_amount, Decimal("50.00"))

    def test_balance_empty_customer(self) -> None:
        """Customer with no invoices → outstanding = 0."""
        qs = Customer.objects.filter(pk=self.customer.pk).with_balance(self.tenant)
        c = qs.get()
        self.assertEqual(c.outstanding_amount, Decimal("0"))

    # ── Overdue count ────────────────────────────────────────────────

    def test_overdue_count_past_due_date(self) -> None:
        """Invoice past due_date → overdue_invoice_count = 1."""
        self._create_invoice(total=Decimal("100.00"), due_date_offset=-5)
        qs = Customer.objects.filter(pk=self.customer.pk).with_balance(self.tenant)
        c = qs.get()
        self.assertEqual(c.overdue_invoice_count, 1)

    def test_overdue_excludes_credit_notes(self) -> None:
        """Credit notes past due_date should not count as overdue."""
        self._create_invoice(total=Decimal("-25.00"), is_credit_note=True, due_date_offset=-5)
        qs = Customer.objects.filter(pk=self.customer.pk).with_balance(self.tenant)
        c = qs.get()
        self.assertEqual(c.overdue_invoice_count, 0)

    def test_overdue_excludes_paid(self) -> None:
        """Paid invoices past due_date should not count as overdue."""
        self._create_invoice(total=Decimal("100.00"), is_paid=True, due_date_offset=-5)
        qs = Customer.objects.filter(pk=self.customer.pk).with_balance(self.tenant)
        c = qs.get()
        self.assertEqual(c.overdue_invoice_count, 0)

    def test_not_overdue_when_future_due_date(self) -> None:
        """Invoice with future due_date → overdue_invoice_count = 0."""
        self._create_invoice(total=Decimal("100.00"), due_date_offset=30)
        qs = Customer.objects.filter(pk=self.customer.pk).with_balance(self.tenant)
        c = qs.get()
        self.assertEqual(c.overdue_invoice_count, 0)

    # ── No duplicate counting (invoice with multiple orders) ────────

    def test_no_double_count_multi_order_invoice(self) -> None:
        """Invoice linked to 2 orders → counted once, not twice."""
        inv = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-MULTI-0001",
            invoice_date=self.today,
            due_date=self.today + timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("0"),
            total_incl_vat=Decimal("100.00"),
            is_paid=False,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )
        # Link 2 orders to the same invoice
        for i in range(2):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                order_number=f"ORD-MULTI-{i}",
                order_date=timezone.now(),
                total=Decimal("50.00"),
                invoice=inv,
                pickup_location=self.location,
            )

        qs = Customer.objects.filter(pk=self.customer.pk).with_balance(self.tenant)
        c = qs.get()
        self.assertEqual(c.outstanding_amount, Decimal("100.00"))


class TestCustomerListApiBalance(MadeFlowTestCase):
    """Test that the customer list API includes balance fields."""

    def setUp(self) -> None:
        super().setUp()
        self.today = timezone.localdate()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
        )

    def test_api_returns_outstanding_fields(self) -> None:
        """Customer list API includes outstanding_amount and overdue_invoice_count."""
        # Create an unpaid overdue invoice
        inv = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-API-0001",
            invoice_date=self.today - timedelta(days=60),
            due_date=self.today - timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            is_paid=False,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="ORD-API-0001",
            order_date=timezone.now(),
            total=Decimal("109.00"),
            invoice=inv,
            pickup_location=self.location,
        )

        resp = self.client.get("/customers/api/list/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        items = data["items"]
        # Find our customer
        item = next(i for i in items if i["id"] == self.customer.pk)
        self.assertEqual(item["outstanding_amount"], "109.00")
        self.assertEqual(item["overdue_invoice_count"], 1)
