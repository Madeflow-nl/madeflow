"""Tests for invoice download view."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant, TenantStaff
from core.test_utils import delete_all_tenants
from customers.models import Customer
from orders.models import Invoice, Order, OrderLine
from products.models import PriceCategory, Product, VatCategory


class InvoiceDownloadViewTests(TestCase):
    """Tests voor /orders/<id>/invoice/ endpoint."""

    def setUp(self) -> None:
        """Maak minimale fixtures aan."""
        cache.clear()
        delete_all_tenants()
        self.user = User.objects.create_user(username="staff", password="test", is_staff=True)
        self.tenant = Tenant.objects.create(
            pk=1,
            name="Testbakkerij",
            slug="testbakkerij",
            kvk_number="12345678",
            btw_number="NL001234567B01",
            iban="NL00INGB0001234567",
            invoice_prefix="TST",
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)

        BrandKit.objects.all().delete()
        BrandKit.objects.create(tenant=self.tenant)

        PriceCategory.objects.create(
            tenant=self.tenant, name="Retail", slug="retail", is_active=True
        )

        # Klant + order + orderlines
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="test@example.com"
        )
        vat9, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.0900")}
        )
        product = Product.objects.create(
            name="Testbrood", is_active=True, vat_category=vat9, tenant=self.tenant
        )

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            billing_name="Test Klant",
            billing_email="test@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
            status="processing",
        )
        OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            tax_rate=Decimal("0.09"),
        )

    def _maak_factuur(self) -> Invoice:
        from orders.services.invoice_service import create_invoice_for_order

        invoice = create_invoice_for_order(self.order, tenant=self.tenant, actor=self.user)
        self.order.refresh_from_db()
        return invoice

    def test_download_returns_pdf(self) -> None:
        self._maak_factuur()
        self.client.force_login(self.user)
        resp = self.client.get(f"/orders/{self.order.id}/invoice/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content[:5] == b"%PDF-")

    def test_download_requires_login(self) -> None:
        resp = self.client.get(f"/orders/{self.order.id}/invoice/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("login", resp["Location"])

    def test_filename_contains_invoice_number(self) -> None:
        self._maak_factuur()
        self.client.force_login(self.user)
        resp = self.client.get(f"/orders/{self.order.id}/invoice/")
        self.assertIn("factuur-TST-", resp["Content-Disposition"])

    def test_download_zonder_factuur_maakt_niets_aan(self) -> None:
        """Een GET leest alleen: geen factuur, geen dagomzet-correctie, wel een melding."""
        from orders.models import DailyRevenue

        self.assertIsNone(self.order.invoice)
        self.client.force_login(self.user)
        resp = self.client.get(f"/orders/{self.order.id}/invoice/", follow=True)
        self.assertRedirects(resp, f"/orders/{self.order.id}/")
        self.order.refresh_from_db()
        self.assertIsNone(self.order.invoice)
        self.assertEqual(Invoice.objects.count(), 0)
        self.assertEqual(DailyRevenue.objects.count(), 0)
        self.assertContains(resp, "nog geen factuur")

    def test_download_laat_bestaande_factuur_ongemoeid(self) -> None:
        invoice = self._maak_factuur()
        self.client.force_login(self.user)
        self.client.get(f"/orders/{self.order.id}/invoice/")
        self.client.get(f"/orders/{self.order.id}/invoice/")
        self.order.refresh_from_db()
        self.assertEqual(self.order.invoice_id, invoice.pk)
        self.assertEqual(Invoice.objects.count(), 1)

    def test_nonexistent_order_returns_404(self) -> None:
        self.client.force_login(self.user)
        resp = self.client.get("/orders/99999/invoice/")
        self.assertEqual(resp.status_code, 404)
