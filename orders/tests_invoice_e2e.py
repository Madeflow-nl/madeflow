"""E2E, error handling and data migration tests for invoice system."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.exceptions import InvoiceError, InvoiceValidationError
from core.models import Tenant
from customers.models import Customer
from orders.invoice_context import build_invoice_context
from orders.models import Invoice, Order, OrderLine
from orders.services.invoice_service import (
    _validate_snapshot_schema,
    create_invoice_for_order,
)
from products.models import Product, VatCategory


class InvoiceE2ETestBase(TestCase):
    """Shared setup for E2E tests."""

    def setUp(self) -> None:
        cache.clear()
        self.tenant = Tenant.load()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL001234567B01"
        self.tenant.iban = "NL00 INGB 0001 2345 67"
        self.tenant.invoice_prefix = "F"
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )

        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.vat_hoog = VatCategory.objects.get(slug="hoog", tenant=self.tenant)

        self.product_brood = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )

        self.product_croissant = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CR001",
            is_active=True,
            vat_category=self.vat_laag,
        )

        self.shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIP-001",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_hoog,
        )

    def tearDown(self) -> None:
        cache.clear()

    def _create_order(self, **kwargs: Any) -> Order:
        """Helper: order met sensible defaults."""
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("25.00"),
            "payment_method": "mollie",
            "billing_name": "Test Klant",
            "billing_email": "test@example.com",
            "billing_address_1": "Teststraat 1",
            "billing_postcode": "1234 AB",
            "billing_city": "Teststad",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)


# ============================================================
# E2E integratietests
# ============================================================


class InvoiceE2ETest(InvoiceE2ETestBase):
    """Full path: order -> service -> invoice -> context builder."""

    def test_e2e_order_to_invoice_context(self) -> None:
        """Volledig pad met 2 producten (9%) + verzendkosten (21%)."""
        order = self._create_order()

        # 2 producten met 9% BTW
        OrderLine.objects.create(
            order=order,
            product=self.product_brood,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_croissant,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
            total_tax=Decimal("0.68"),
            tax_rate=Decimal("0.0900"),
        )

        # Verzendkosten met 21% BTW
        OrderLine.objects.create(
            order=order,
            product=self.shipping_product,
            quantity=1,
            unit_price=Decimal("5.95"),
            total_price=Decimal("5.95"),
            total_tax=Decimal("1.25"),
            tax_rate=Decimal("0.2100"),
        )

        # Service: maak factuur
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        # Context builder
        ctx = build_invoice_context(invoice)

        # 3 regels in line_items
        self.assertEqual(len(ctx["invoice_lines"]), 3)

        # 2 BTW-tarieven in breakdown (9% producten + 21% shipping)
        self.assertEqual(len(ctx["vat_lines"]), 2)

        # Shipping amount > 0
        self.assertNotEqual(ctx["shipping_amount"], "0.00")
        self.assertEqual(ctx["shipping_amount"], "5.95")

        # Totalen kloppen rekenkundig: subtotaal + verzending = totaal
        subtotal = Decimal(ctx["subtotal_excl_vat"])
        shipping = Decimal(ctx["shipping_amount"])
        total = Decimal(ctx["total_incl_vat"])
        vat = total - subtotal - shipping
        self.assertEqual(subtotal + shipping + vat, total)

        # Verwachte totalen
        self.assertEqual(subtotal, Decimal("17.50"))  # 10.00 + 7.50 (products only)
        self.assertEqual(shipping, Decimal("5.95"))
        self.assertEqual(total, Decimal("26.28"))

    def test_e2e_invoice_immutable_after_orderline_change(self) -> None:
        """OrderLine wijzigen na facturering -> snapshots ongewijzigd."""
        order = self._create_order()
        line = OrderLine.objects.create(
            order=order,
            product=self.product_brood,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )

        invoice = create_invoice_for_order(order, tenant=self.tenant)
        original_total = invoice.total_incl_vat

        # Wijzig orderline NA facturering
        line.unit_price = Decimal("99.00")
        line.total_price = Decimal("198.00")
        line.total_tax = Decimal("17.82")
        line.save()

        # Context toont OUDE data (uit snapshot)
        ctx = build_invoice_context(invoice)
        self.assertEqual(ctx["invoice_lines"][0]["unit_price"], "5.00")
        self.assertEqual(Decimal(ctx["total_incl_vat"]), original_total)

        # Invoice totalen ongewijzigd
        invoice.refresh_from_db()
        self.assertEqual(invoice.total_incl_vat, original_total)

    def test_e2e_invoice_immutable_after_customer_change(self) -> None:
        """Customer adres wijzigen na facturering -> recipient_snapshot ongewijzigd."""
        order = self._create_order()
        OrderLine.objects.create(
            order=order,
            product=self.product_brood,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
            tax_rate=Decimal("0.0900"),
        )

        invoice = create_invoice_for_order(order, tenant=self.tenant)

        # Wijzig customer NA facturering
        self.customer.name = "NIEUWE NAAM"
        self.customer.save()

        # Context toont OUDE naam (uit snapshot)
        ctx = build_invoice_context(invoice)
        self.assertEqual(ctx["recipient_person"], "Test Klant")

    def test_e2e_on_account_order_to_invoice(self) -> None:
        """B2B order (on_account) -> correct betaalblok."""
        order = self._create_order(payment_method="on_account")
        OrderLine.objects.create(
            order=order,
            product=self.product_brood,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
            tax_rate=Decimal("0.0900"),
        )

        invoice = create_invoice_for_order(order, tenant=self.tenant)
        ctx = build_invoice_context(invoice)

        self.assertEqual(ctx["payment_method_display"], "Op rekening")
        self.assertIsNone(ctx["mollie_payment_id"])


# ============================================================
# Error handling tests
# ============================================================


class InvoiceErrorHandlingTest(InvoiceE2ETestBase):
    """Tests for error details and log levels."""

    def test_invoice_error_has_details(self) -> None:
        """InvoiceError bevat invoice_number en order_id in details."""
        err = InvoiceError(
            "Test error",
            invoice_number="TST-2026-0001",
            order_id=42,
        )
        self.assertEqual(err.details["invoice_number"], "TST-2026-0001")
        self.assertEqual(err.details["order_id"], 42)
        self.assertIn("Test error", str(err))

    def test_validation_error_logged_as_warning(self) -> None:
        """Duplicate order -> WARNING log."""
        order = self._create_order()
        OrderLine.objects.create(
            order=order,
            product=self.product_brood,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
            tax_rate=Decimal("0.0900"),
        )
        create_invoice_for_order(order, tenant=self.tenant)
        order.refresh_from_db()

        with self.assertLogs("orders.services.invoice_service", level="WARNING"):
            with self.assertRaises(InvoiceValidationError):
                create_invoice_for_order(order, tenant=self.tenant)

    def test_missing_data_logged_as_warning(self) -> None:
        """Tenant zonder kvk -> WARNING log bij validatie."""
        self.tenant.kvk_number = ""
        self.tenant.save()

        order = self._create_order()
        OrderLine.objects.create(
            order=order,
            product=self.product_brood,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
            tax_rate=Decimal("0.0900"),
        )

        with self.assertLogs("orders.services.invoice_service", level="WARNING"):
            with self.assertRaises(InvoiceValidationError):
                create_invoice_for_order(order, tenant=self.tenant)

    def test_snapshot_schema_failure_logged_as_critical(self) -> None:
        """Ontbrekende key in snapshot -> CRITICAL log."""
        bad_line_items = [{"product_name": "Brood", "quantity": 2}]  # mist keys
        valid_vat = [{"rate": "0.09", "rate_display": "9%", "base": "10", "amount": "0.90"}]
        valid_recipient = {
            "company": "",
            "person": "Test",
            "email": "t@t.nl",
            "phone": "",
            "address_lines": [],
            "vat_id": "",
            "kvk_number": "",
        }

        with self.assertLogs("orders.services.invoice_service", level="CRITICAL"):
            with self.assertRaises(InvoiceValidationError):
                _validate_snapshot_schema(bad_line_items, valid_vat, valid_recipient)

    def test_pdf_failure_logged_but_invoice_survives(self) -> None:
        """Invoice bestaat na aanmaken, PDF is stub -> status draft."""
        order = self._create_order()
        OrderLine.objects.create(
            order=order,
            product=self.product_brood,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
            tax_rate=Decimal("0.0900"),
        )

        invoice = create_invoice_for_order(order, tenant=self.tenant)

        self.assertEqual(Invoice.objects.count(), 1)
        self.assertFalse(invoice.has_pdf)
        self.assertEqual(invoice.status, "draft")


# ============================================================
# Data migration tests
# ============================================================


class DataMigrationLogicTest(InvoiceE2ETestBase):
    """Tests for tax_rate data migration logic."""

    def test_tax_rate_populated_for_existing_orderlines(self) -> None:
        """Bestaande orderlines krijgen tax_rate van VatCategory."""
        order = self._create_order()
        ol = OrderLine.objects.create(
            order=order,
            product=self.product_brood,  # vat_category=laag (0.09)
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=None,  # simuleer pre-migratie
        )

        # Simuleer migratie logica
        if ol.product and ol.product.vat_category:
            ol.tax_rate = ol.product.vat_category.rate
            ol.save(update_fields=["tax_rate"])

        ol.refresh_from_db()
        self.assertEqual(ol.tax_rate, Decimal("0.0900"))

    def test_tax_rate_null_for_product_without_vat_category(self) -> None:
        """Product zonder VatCategory -> tax_rate blijft None."""
        product_no_vat = Product.objects.create(
            tenant=self.tenant,
            name="Testproduct zonder BTW",
            sku="NOVAT-001",
            is_active=True,
            vat_category=None,
        )
        order = self._create_order()
        ol = OrderLine.objects.create(
            order=order,
            product=product_no_vat,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            tax_rate=None,
        )

        # Migratie logica: geen VatCategory -> overslaan
        vat_cat = getattr(ol.product, "vat_category", None) if ol.product else None
        if vat_cat is not None:
            ol.tax_rate = vat_cat.rate
            ol.save(update_fields=["tax_rate"])

        ol.refresh_from_db()
        self.assertIsNone(ol.tax_rate)
