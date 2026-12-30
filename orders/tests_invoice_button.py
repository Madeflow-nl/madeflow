"""Tests for invoice button visibility in order detail and QuickView (BUG-012)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Invoice, Order, OrderLine, PickupLocation
from products.models import Product


class InvoiceButtonTestBase(TestCase):
    """Shared setup for invoice button tests."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="baker", password="testpass123", is_staff=True
        )
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="test@example.com"
        )
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(name="Croissant", tenant=self.tenant)

    def _create_order(self, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "pickup_location": self.location,
            "total": Decimal("25.00"),
            "is_seen": True,
            "fulfilment_type": "pickup",
        }
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("25.00"),
        )
        return order

    def _create_invoice(self) -> Invoice:
        return Invoice.objects.create(
            invoice_number="TST-2026-0001",
            tenant=self.tenant,
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("22.94"),
            total_vat=Decimal("2.06"),
            total_incl_vat=Decimal("25.00"),
            line_items=[
                {
                    "product_name": "Croissant",
                    "quantity": 1,
                    "unit_price": "25.00",
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.06",
                    "is_shipping": False,
                }
            ],
            vat_breakdown=[
                {
                    "rate": "0.0900",
                    "rate_display": "9%",
                    "base": "22.94",
                    "amount": "2.06",
                }
            ],
            recipient_snapshot={
                "company": "",
                "person": "Test Klant",
                "email": "test@example.com",
                "phone": "",
                "address_lines": [],
                "vat_id": "",
                "kvk_number": "",
            },
        )


class OrderDetailInvoiceButtonTests(InvoiceButtonTestBase):
    """Tests for invoice button on order detail page."""

    def _get_detail_content(self, order: Order) -> str:
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def test_processing_order_shows_invoice_button(self) -> None:
        order = self._create_order(status="processing")
        content = self._get_detail_content(order)
        self.assertIn("Factuur aanmaken", content)

    def test_ready_pickup_order_shows_invoice_button(self) -> None:
        order = self._create_order(status="ready_pickup")
        content = self._get_detail_content(order)
        self.assertIn("Factuur aanmaken", content)

    def test_completed_order_shows_invoice_button(self) -> None:
        order = self._create_order(status="completed")
        content = self._get_detail_content(order)
        self.assertIn("Factuur aanmaken", content)

    def test_cancelled_order_hides_invoice_button(self) -> None:
        order = self._create_order(status="cancelled")
        content = self._get_detail_content(order)
        self.assertNotIn("Factuur aanmaken", content)

    def test_existing_invoice_shows_badge_and_download(self) -> None:
        invoice = self._create_invoice()
        order = self._create_order(status="completed", invoice=invoice)

        content = self._get_detail_content(order)
        self.assertIn(invoice.invoice_number, content)
        self.assertIn(f"Factuur {invoice.invoice_number}", content)
        self.assertNotIn("Factuur aanmaken", content)


class QuickViewInvoiceTests(InvoiceButtonTestBase):
    """Tests for invoice section in QuickView."""

    def _get_quickview_content(self, order: Order) -> str:
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def test_quickview_shows_invoice_button_for_processing(self) -> None:
        order = self._create_order(status="processing")
        content = self._get_quickview_content(order)
        self.assertIn("Factuur aanmaken", content)

    def test_quickview_hides_invoice_button_for_cancelled(self) -> None:
        order = self._create_order(status="cancelled")
        content = self._get_quickview_content(order)
        self.assertNotIn("Factuur aanmaken", content)

    def test_quickview_shows_invoice_badge_when_exists(self) -> None:
        invoice = self._create_invoice()
        order = self._create_order(status="completed", invoice=invoice)

        content = self._get_quickview_content(order)
        self.assertIn(invoice.invoice_number, content)
        self.assertIn("Download factuur", content)
        self.assertNotIn("Factuur aanmaken", content)
