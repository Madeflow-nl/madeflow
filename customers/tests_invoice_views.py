"""Tests for customer invoice preview + generate views."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomerAccount
from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from products.models import Product, VatCategory


class CustomerInvoiceViewTestBase(MadeFlowTestCase):
    """Shared setup for customer invoice preview/generate tests."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()

        # Tenant needs kvk/btw/iban for invoice generation
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.invoice_prefix = "TST"
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.invoice_payment_terms_days = 14
        self.brandkit.save()

        self.user.is_staff = True
        self.user.save()

        self.vat_hoog = VatCategory.objects.get(slug="hoog", tenant=self.tenant)

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )

        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
            invoice_frequency="monthly",
            next_invoice_date=date(2026, 4, 1),
        )
        self.client.force_login(self.user)

    def tearDown(self) -> None:
        cache.clear()

    def _create_order(self, **kwargs: Any) -> Order:
        """Create an order with sensible defaults and a line item."""
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "payment_method": "on_account",
            "order_date": timezone.now(),
            "pickup_date": date(2026, 3, 10),
            "total": Decimal("25.00"),
            "billing_name": "Test Klant",
            "billing_email": "test@example.com",
            "billing_address_1": "Teststraat 1",
            "billing_postcode": "1234 AB",
            "billing_city": "Teststad",
        }
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )
        return order


class CustomerInvoicePreviewTest(CustomerInvoiceViewTestBase):
    """Tests for customer_invoice_preview endpoint."""

    def test_preview_with_orders(self) -> None:
        """Preview returns outstanding orders data."""
        self._create_order(pickup_date=date(2026, 3, 10), total=Decimal("45.50"))
        self._create_order(pickup_date=date(2026, 3, 12), total=Decimal("62.00"))

        url = reverse("customers:customer_invoice_preview", args=[self.customer.pk])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["has_orders"])
        self.assertEqual(data["order_count"], 2)
        self.assertEqual(len(data["orders"]), 2)
        self.assertEqual(data["customer_name"], "Test Klant")

    def test_preview_without_orders(self) -> None:
        """Preview returns empty state when no outstanding orders."""
        url = reverse("customers:customer_invoice_preview", args=[self.customer.pk])
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["has_orders"])
        self.assertEqual(data["order_count"], 0)
        self.assertEqual(data["orders"], [])

    def test_preview_excludes_already_invoiced_orders(self) -> None:
        """Preview doesn't include orders that already have an invoice."""
        from orders.models import Invoice

        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="TST-2026-0001",
            invoice_date=date.today(),
            due_date=date(2026, 4, 1),
            total_excl_vat=Decimal("25.00"),
            total_vat=Decimal("2.25"),
            total_incl_vat=Decimal("27.25"),
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={
                "company": "",
                "person": "Test",
                "email": "t@t.nl",
                "phone": "",
                "address_lines": [],
                "vat_id": "",
                "kvk_number": "",
            },
        )
        self._create_order(invoice=invoice)
        self._create_order(pickup_date=date(2026, 3, 15))

        url = reverse("customers:customer_invoice_preview", args=[self.customer.pk])
        response = self.client.get(url)
        data = response.json()
        self.assertEqual(data["order_count"], 1)

    def test_preview_excludes_non_on_account_orders(self) -> None:
        """Preview excludes orders with different payment methods."""
        self._create_order(payment_method="ideal")
        self._create_order(payment_method="on_account")

        url = reverse("customers:customer_invoice_preview", args=[self.customer.pk])
        data = self.client.get(url).json()
        self.assertEqual(data["order_count"], 1)


class CustomerGenerateInvoiceTest(CustomerInvoiceViewTestBase):
    """Tests for customer_generate_invoice endpoint."""

    def test_generate_happy_path(self) -> None:
        """Generate creates a draft invoice and returns URL."""
        self._create_order(pickup_date=date(2026, 3, 10))
        self._create_order(pickup_date=date(2026, 3, 12))

        url = reverse("customers:customer_generate_invoice", args=[self.customer.pk])
        response = self.client.post(url)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("invoice_id", data)
        self.assertIn("invoice_url", data)
        self.assertTrue(data["invoice_url"].startswith("/orders/facturen/"))

        # Verify orders are now linked to invoice
        orders = Order.objects.filter(customer=self.customer, invoice__isnull=False)
        self.assertEqual(orders.count(), 2)

    def test_generate_no_orders_returns_400(self) -> None:
        """Generate returns 400 when no outstanding orders."""
        url = reverse("customers:customer_generate_invoice", args=[self.customer.pk])
        response = self.client.post(url)

        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertEqual(data["error"], "Geen openstaande bestellingen")

    def test_generate_updates_account_scheduling(self) -> None:
        """Generate updates last_invoiced_at and next_invoice_date."""
        self._create_order()

        self.assertIsNone(self.account.last_invoiced_at)

        url = reverse("customers:customer_generate_invoice", args=[self.customer.pk])
        self.client.post(url)

        self.account.refresh_from_db()
        self.assertIsNotNone(self.account.last_invoiced_at)
        self.assertIsNotNone(self.account.next_invoice_date)

    def test_generate_creates_draft_not_sent(self) -> None:
        """Generated invoice is always draft (not sent), regardless of auto_send."""
        self.tenant.auto_send_invoices = True
        self.tenant.save()
        self._create_order()

        url = reverse("customers:customer_generate_invoice", args=[self.customer.pk])
        data = self.client.post(url).json()

        from orders.models import Invoice

        invoice = Invoice.objects.get(pk=data["invoice_id"])
        self.assertIsNone(invoice.sent_at)
        self.assertFalse(invoice.is_paid)

    def test_generate_requires_post(self) -> None:
        """GET to generate endpoint returns 405."""
        url = reverse("customers:customer_generate_invoice", args=[self.customer.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 405)
