"""Tests voor create_collected_invoice: het verzamelfactuur-vangnet.

Tweede laag (ADR-0002 regel 2) boven de engine create_invoice_for_orders: elke order
moet in Order.objects.billable(tenant) zitten (single source, hergebruikt - niet
nageschreven). Hergebruikt de fixtures van InvoiceServiceTestBase (tenant met kvk/btw/iban,
brandkit, customer, product).

Tenant-isolatie wordt hier niet herhaald: create_collected_invoice delegeert naar de
tenant-gescopete billable(), waarvan de cross-tenant-test in tests_order_billable
(TwoTenantTestCase) staat.
"""

from __future__ import annotations

from core.exceptions import InvoiceValidationError
from orders.models import Order
from orders.services.invoice_service import create_collected_invoice
from orders.tests_invoice_service import InvoiceServiceTestBase


class CreateCollectedInvoiceTest(InvoiceServiceTestBase):
    """Alleen orders die in billable() zitten mogen in een verzamelfactuur."""

    def _billable_order(self) -> Order:
        return self._create_order_with_lines(status="completed", payment_method="on_account")

    def test_billable_orders_create_invoice(self) -> None:
        """Completed + on_account orders zonder factuur -> verzamelfactuur aangemaakt."""
        o1 = self._billable_order()
        o2 = self._billable_order()

        invoice = create_collected_invoice([o1, o2], self.tenant)

        self.assertIsNotNone(invoice.id)
        o1.refresh_from_db()
        o2.refresh_from_db()
        self.assertEqual(o1.invoice_id, invoice.id)
        self.assertEqual(o2.invoice_id, invoice.id)

    def test_pending_order_rejected(self) -> None:
        """Niet-voltooide order valt buiten billable() -> geweigerd."""
        order = self._create_order_with_lines(status="processing", payment_method="on_account")
        with self.assertRaises(InvoiceValidationError):
            create_collected_invoice([order], self.tenant)

    def test_non_on_account_order_rejected(self) -> None:
        """Niet-on_account order (mollie) valt buiten billable() -> geweigerd."""
        order = self._create_order_with_lines(status="completed", payment_method="mollie")
        with self.assertRaises(InvoiceValidationError):
            create_collected_invoice([order], self.tenant)

    def test_already_invoiced_order_rejected(self) -> None:
        """Een reeds gefactureerde order is niet meer billable -> tweede poging geweigerd."""
        order = self._billable_order()
        create_collected_invoice([order], self.tenant)
        order.refresh_from_db()

        with self.assertRaises(InvoiceValidationError):
            create_collected_invoice([order], self.tenant)

    def test_mixed_billable_and_pending_rejected(self) -> None:
        """Eén niet-billable order in de lijst weigert de hele verzamelfactuur (fail-closed)."""
        ok = self._billable_order()
        pending = self._create_order_with_lines(status="processing", payment_method="on_account")

        with self.assertRaises(InvoiceValidationError):
            create_collected_invoice([ok, pending], self.tenant)

        # Fail-closed: er is geen factuur aangemaakt en de geldige order blijft billable.
        ok.refresh_from_db()
        self.assertIsNone(ok.invoice_id)
