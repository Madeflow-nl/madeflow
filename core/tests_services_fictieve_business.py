"""De fictieve bedrijfsflow sluit aan op de echte BTW-, factuur- en productielogica."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from core.models import Tenant
from core.services._fictieve_demo_business import _seed_business
from core.services._fictieve_demo_catalog import _seed_catalog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.invoice_context import build_invoice_context
from orders.models import Invoice, Order
from payments.models import Payment
from production.services._production import get_order_quantities, get_stock_quantities


class FictieveBusinessTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.demo = Tenant.objects.create(
            name="Voorbeeldbakkerij (DEMO)",
            slug="bedrijfsdemo",
            is_demo=True,
            kvk_number="DEMO-KVK",
            btw_number="DEMO-BTW",
            iban="DEMO-GEEN-REKENING",
        )
        self.catalog = _seed_catalog(self.demo)
        clock = self.enterContext(patch("orders.services.invoice_service.date", wraps=date))
        clock.today.return_value = self.FIXED_NOW.date()

    def test_paid_invoice_callbacks_and_open_business_order_are_consistent(self) -> None:
        with (
            patch(
                "orders.services.invoice_email.create_invoice_payment_link",
                side_effect=AssertionError("provider"),
            ),
            self.captureOnCommitCallbacks(execute=True) as callbacks,
        ):
            invoice = _seed_business(self.demo, self.catalog)
        self.assertGreaterEqual(len(callbacks), 1)
        self.assertTrue(invoice.is_paid)
        self.assertEqual(invoice.total_incl_vat, Decimal("13.70"))
        self.assertEqual(invoice.invoice_date, self.FIXED_NOW.date())
        context = build_invoice_context(invoice)
        self.assertEqual(context["payment_status_display"], "Betaald")
        self.assertEqual(context["recipient_email"], "particulier@example.invalid")
        payment = Payment.objects.get(order__tenant=self.demo)
        self.assertEqual(payment.amount, invoice.total_incl_vat)
        self.assertIsNone(payment.mollie_payment_id)
        assert payment.order is not None
        self.assertTrue(payment.order.is_paid)
        self.assertEqual(payment.order.outstanding_balance, Decimal("0.00"))
        billable = Order.objects.billable(self.demo).get()
        self.assertEqual(billable.customer.company_name, "Voorbeeldzaak (fictief)")
        self.assertIsNone(billable.invoice_id)
        self.assertFalse(Invoice.objects.filter(tenant=self.other_tenant).exists())
        self.assertFalse(Order.objects.filter(tenant=self.other_tenant).exists())

    def test_production_uses_planned_orders_and_separate_extra_stock(self) -> None:
        _seed_business(self.demo, self.catalog)
        day = self.FIXED_NOW.date() + timedelta(days=1)
        quantities = {
            row["product_id"]: row["order_qty"] for row in get_order_quantities(self.demo, day)
        }
        self.assertEqual(quantities[self.catalog.products[0].pk], 3)
        self.assertEqual(get_stock_quantities(self.demo, day)[0]["stock_qty"], 2)
        self.assertFalse(self.demo.customers.filter(baking_reminder_enabled=True).exists())

    def test_invoice_failure_rolls_back_customers_orders_and_production(self) -> None:
        with patch(
            "core.services._fictieve_demo_business.create_invoice_for_order",
            side_effect=ValueError("factuur"),
        ):
            with self.assertRaisesMessage(ValueError, "factuur"):
                _seed_business(self.demo, self.catalog)
        self.assertFalse(Order.objects.filter(tenant=self.demo).exists())
        self.assertFalse(self.demo.customers.exists())
