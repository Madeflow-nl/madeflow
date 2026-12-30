"""Tests for invoice_service.py."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.exceptions import InvoicePDFError, InvoiceValidationError
from core.models import Tenant
from core.test_utils import TempMediaMixin
from customers.models import Customer
from orders.models import Invoice, InvoiceCounter, Order, OrderLine
from orders.services.invoice_service import (
    _resolve_tax_rate,
    _validate_snapshot_schema,
    create_invoice_for_order,
    create_invoice_for_orders,
    regenerate_invoice_pdf,
)
from products.models import PriceCategory, Product, VatCategory


class InvoiceServiceTestBase(TestCase):
    """Shared setup for invoice service tests."""

    def setUp(self) -> None:
        cache.clear()
        self.tenant = Tenant.load()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.invoice_prefix = "TST"
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.invoice_payment_terms_days = 14
        self.brandkit.save()

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )

        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.vat_hoog = VatCategory.objects.get(slug="hoog", tenant=self.tenant)

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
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
            "billing_name": "Test Klant",
            "billing_email": "test@example.com",
            "billing_address_1": "Teststraat 1",
            "billing_postcode": "1234 AB",
            "billing_city": "Teststad",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def _create_order_with_lines(self, **order_kwargs: Any) -> Order:
        """Helper: order met standaard orderlines."""
        order = self._create_order(**order_kwargs)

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


# ============================================================
# Happy path tests
# ============================================================


class CreateInvoiceHappyPathTest(InvoiceServiceTestBase):
    """Tests for create_invoice_for_order happy path."""

    def test_create_invoice_happy_path(self) -> None:
        """Invoice aangemaakt met correcte snapshots, order gekoppeld."""
        order = self._create_order_with_lines()
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        self.assertIsNotNone(invoice.id)
        self.assertEqual(Invoice.objects.count(), 1)

        order.refresh_from_db()
        self.assertEqual(order.invoice, invoice)
        self.assertEqual(len(invoice.line_items), 1)
        self.assertIsInstance(invoice.vat_breakdown, list)
        self.assertIsInstance(invoice.recipient_snapshot, dict)

    def test_create_invoice_number_format(self) -> None:
        """invoice_number matcht TST-{year}-0001."""
        order = self._create_order_with_lines()
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        year = date.today().year
        self.assertEqual(invoice.invoice_number, f"TST-{year}-0001")

    def test_create_invoice_custom_prefix(self) -> None:
        """Tenant prefix 'KEK' -> KEK-{year}-0001."""
        self.tenant.invoice_prefix = "KEK"
        self.tenant.save()

        order = self._create_order_with_lines()
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        year = date.today().year
        self.assertEqual(invoice.invoice_number, f"KEK-{year}-0001")

    def test_create_invoice_order_linked(self) -> None:
        """order.invoice == nieuwe invoice."""
        order = self._create_order_with_lines()
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        order.refresh_from_db()
        self.assertEqual(order.invoice_id, invoice.id)

    def test_create_invoice_tenant_set(self) -> None:
        """invoice.tenant == Tenant.load()."""
        order = self._create_order_with_lines()
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        self.assertEqual(invoice.tenant_id, self.tenant.id)

    def test_create_invoice_date_is_today(self) -> None:
        """invoice_date == date.today()."""
        order = self._create_order_with_lines()
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        self.assertEqual(invoice.invoice_date, date.today())

    def test_create_invoice_due_date_correct(self) -> None:
        """due_date == today + payment_terms_days."""
        order = self._create_order_with_lines()
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        expected = date.today() + timedelta(days=14)
        self.assertEqual(invoice.due_date, expected)


# ============================================================
# Snapshot tests
# ============================================================


class CreateInvoiceBetaallinkTest(InvoiceServiceTestBase):
    """Na de commit krijgt een open factuur een Mollie-betaallink (iDEAL-kaart op de PDF)."""

    def test_open_factuur_krijgt_betaallink_na_commit(self) -> None:
        from unittest.mock import patch

        order = self._create_order_with_lines()
        with patch("orders.services.invoice_email.create_invoice_payment_link") as maak:
            with self.captureOnCommitCallbacks(execute=True):
                invoice = create_invoice_for_order(order, tenant=self.tenant)

        maak.assert_called_once()
        self.assertEqual(maak.call_args.args[0].pk, invoice.pk)

    def test_geen_link_voor_de_commit(self) -> None:
        """Externe call mag nooit binnen de factuur-transactie draaien."""
        from unittest.mock import patch

        order = self._create_order_with_lines()
        with patch("orders.services.invoice_email.create_invoice_payment_link") as maak:
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                create_invoice_for_order(order, tenant=self.tenant)
            maak.assert_not_called()
        self.assertEqual(len(callbacks), 1)

    def test_intussen_betaalde_factuur_krijgt_geen_link(self) -> None:
        from unittest.mock import patch

        order = self._create_order_with_lines()
        with patch("orders.services.invoice_email.create_invoice_payment_link") as maak:
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                invoice = create_invoice_for_order(order, tenant=self.tenant)
            Invoice.objects.filter(pk=invoice.pk).update(is_paid=True)
            for callback in callbacks:
                callback()

        maak.assert_not_called()


class CreateInvoiceSnapshotTest(InvoiceServiceTestBase):
    """Tests for snapshot correctness."""

    def test_create_invoice_snapshot_totals(self) -> None:
        """Totalen kloppen met orderlines."""
        order = self._create_order_with_lines()
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        # OrderLine: qty=2, unit=5.00, total=10.00 (incl BTW), tax=0.90
        self.assertEqual(invoice.total_incl_vat, Decimal("10.90"))
        self.assertEqual(invoice.total_vat, Decimal("0.90"))
        self.assertEqual(invoice.total_excl_vat, Decimal("10.00"))

    def test_create_invoice_snapshot_line_items(self) -> None:
        """line_items bevat alle orderregels, bedragen als strings."""
        order = self._create_order_with_lines()
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        self.assertEqual(len(invoice.line_items), 1)
        item = invoice.line_items[0]
        self.assertEqual(item["product_name"], "Brood")
        self.assertEqual(item["quantity"], 2)
        self.assertIsInstance(item["unit_price"], str)
        self.assertIsInstance(item["line_total"], str)
        self.assertIsInstance(item["line_tax"], str)
        self.assertIsInstance(item["tax_rate"], str)
        self.assertEqual(item["is_shipping"], False)

    def test_snapshot_product_name_includes_variant(self) -> None:
        """Variant-regel: product_name toont 'Naam (Variant)' in de snapshot."""
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            variant_name="Groot",
            sku="BR001-G",
            is_active=True,
            parent=self.product,
            vat_category=self.vat_laag,
        )
        order = self._create_order()
        OrderLine.objects.create(
            order=order,
            product=variant,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
            tax_rate=Decimal("0.0900"),
        )
        invoice = create_invoice_for_order(order, tenant=self.tenant)
        self.assertEqual(invoice.line_items[0]["product_name"], "Brood (Groot)")

    def test_create_invoice_snapshot_vat_breakdown(self) -> None:
        """BTW gegroepeerd per tarief, rate_display correct."""
        order = self._create_order_with_lines()
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        self.assertEqual(len(invoice.vat_breakdown), 1)
        vat = invoice.vat_breakdown[0]
        self.assertEqual(vat["rate"], "0.0900")
        self.assertEqual(vat["rate_display"], "9%")
        self.assertIsInstance(vat["base"], str)
        self.assertIsInstance(vat["amount"], str)

    def test_create_invoice_snapshot_recipient(self) -> None:
        """Klantgegevens uit order billing velden."""
        order = self._create_order_with_lines()
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        r = invoice.recipient_snapshot
        self.assertEqual(r["person"], "Test Klant")
        self.assertEqual(r["email"], "test@example.com")
        self.assertIn("Teststraat 1", r["address_lines"])

    def test_create_invoice_recipient_fallback(self) -> None:
        """billing_name leeg -> customer.name in snapshot."""
        order = self._create_order_with_lines(billing_name="")
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        self.assertEqual(invoice.recipient_snapshot["person"], "Test Klant")

    def test_create_invoice_recipient_b2b(self) -> None:
        """vat_id en kvk_number in snapshot."""
        order = self._create_order_with_lines(
            billing_company="Bakkerij BV",
            billing_vat_id="NL999999999B01",
            billing_kvk_number="87654321",
        )
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        r = invoice.recipient_snapshot
        self.assertEqual(r["company"], "Bakkerij BV")
        self.assertEqual(r["vat_id"], "NL999999999B01")
        self.assertEqual(r["kvk_number"], "87654321")

    def test_create_invoice_recipient_dedup_person_equals_company_same_case(self) -> None:
        """Zakelijke order met customer.name == billing_company -> person leeg, company gevuld."""
        self.customer.name = "Herberg De Wilg"
        self.customer.save(update_fields=["name"])
        order = self._create_order_with_lines(
            billing_name="",  # forceer fallback naar customer.name
            billing_company="Herberg De Wilg",
        )
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        r = invoice.recipient_snapshot
        self.assertEqual(r["person"], "")
        self.assertEqual(r["company"], "Herberg De Wilg")

    def test_create_invoice_recipient_dedup_person_equals_company_different_case_whitespace(
        self,
    ) -> None:
        """Dedup is case- en whitespace-insensitief (strip+lower-vergelijking)."""
        self.customer.name = "  herberg De wilg  "
        self.customer.save(update_fields=["name"])
        order = self._create_order_with_lines(
            billing_name="",
            billing_company="Herberg De Wilg",
        )
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        r = invoice.recipient_snapshot
        self.assertEqual(r["person"], "")
        self.assertEqual(r["company"], "Herberg De Wilg")

    def test_create_invoice_recipient_no_dedup_when_real_contact_person(self) -> None:
        """Anti-overshoot: zakelijke order met echte contactpersoon behoudt person."""
        order = self._create_order_with_lines(
            billing_name="Jan Janssen",
            billing_company="Herberg De Wilg",
        )
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        r = invoice.recipient_snapshot
        self.assertEqual(r["person"], "Jan Janssen")
        self.assertEqual(r["company"], "Herberg De Wilg")

    def test_create_invoice_shipping_in_line_items(self) -> None:
        """Verzendkosten regel heeft is_shipping=True."""
        order = self._create_order_with_lines()
        OrderLine.objects.create(
            order=order,
            product=self.shipping_product,
            quantity=1,
            unit_price=Decimal("5.95"),
            total_price=Decimal("5.95"),
            total_tax=Decimal("1.25"),
            tax_rate=Decimal("0.2100"),
        )

        invoice = create_invoice_for_order(order, tenant=self.tenant)

        shipping_items = [i for i in invoice.line_items if i["is_shipping"]]
        self.assertEqual(len(shipping_items), 1)
        self.assertEqual(shipping_items[0]["product_name"], "Verzendkosten")


# ============================================================
# Error / validation tests
# ============================================================


class CreateInvoiceValidationTest(InvoiceServiceTestBase):
    """Tests for validation errors."""

    def test_create_invoice_duplicate_blocked(self) -> None:
        """Order met factuur -> InvoiceValidationError."""
        order = self._create_order_with_lines()
        create_invoice_for_order(order, tenant=self.tenant)

        # Probeer nogmaals
        order.refresh_from_db()
        with self.assertRaises(InvoiceValidationError) as ctx:
            create_invoice_for_order(order, tenant=self.tenant)
        self.assertIn("al een factuur", str(ctx.exception))

    def test_create_invoice_no_kvk(self) -> None:
        """Tenant zonder kvk -> InvoiceValidationError."""
        self.tenant.kvk_number = ""
        self.tenant.save()

        order = self._create_order_with_lines()
        with self.assertRaises(InvoiceValidationError) as ctx:
            create_invoice_for_order(order, tenant=self.tenant)
        self.assertIn("kvk_number", str(ctx.exception))

    def test_create_invoice_no_btw(self) -> None:
        """Tenant zonder btw -> InvoiceValidationError."""
        self.tenant.btw_number = ""
        self.tenant.save()

        order = self._create_order_with_lines()
        with self.assertRaises(InvoiceValidationError) as ctx:
            create_invoice_for_order(order, tenant=self.tenant)
        self.assertIn("btw_number", str(ctx.exception))

    def test_create_invoice_no_iban(self) -> None:
        """Tenant zonder iban -> InvoiceValidationError."""
        self.tenant.iban = ""
        self.tenant.save()

        order = self._create_order_with_lines()
        with self.assertRaises(InvoiceValidationError) as ctx:
            create_invoice_for_order(order, tenant=self.tenant)
        self.assertIn("iban", str(ctx.exception))

    def test_create_invoice_no_orderlines(self) -> None:
        """Order zonder regels -> InvoiceValidationError."""
        order = self._create_order()  # Geen lines
        with self.assertRaises(InvoiceValidationError) as ctx:
            create_invoice_for_order(order, tenant=self.tenant)
        self.assertIn("geen orderlines", str(ctx.exception))

    def test_create_invoice_year_rollover(self) -> None:
        """Nieuw jaar start bij 0001."""
        # Maak counter voor 2027 op 0, zodat volgende nummer 1 wordt
        InvoiceCounter.objects.create(tenant=self.tenant, year=2027, last_number=0)

        order = self._create_order_with_lines()
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        # Het nummer gebruikt date.today().year, dus TST-{this_year}-0001
        year = date.today().year
        self.assertEqual(invoice.invoice_number, f"TST-{year}-0001")

    def test_invoice_prefix_validation(self) -> None:
        """Tenant met prefix met spatie -> ValidationError bij full_clean()."""
        self.tenant.invoice_prefix = "AB CD"
        with self.assertRaises(ValidationError):
            self.tenant.full_clean()

    def test_pdf_failure_does_not_rollback_invoice(self) -> None:
        """Invoice bestaat na create_invoice_for_order (PDF is stub)."""
        order = self._create_order_with_lines()
        create_invoice_for_order(order, tenant=self.tenant)
        self.assertEqual(Invoice.objects.count(), 1)


# ============================================================
# create_invoice_for_orders tests (verzamelfactuur)
# ============================================================


class CreateInvoiceForOrdersTest(InvoiceServiceTestBase):
    """Tests for create_invoice_for_orders (multi-order & wrapper)."""

    # --- Multi-order happy path ---

    def test_multi_order_happy_path(self) -> None:
        """Verzamelfactuur met 2 orders: Invoice aangemaakt, orders gekoppeld."""
        o1 = self._create_order_with_lines()
        o2 = self._create_order_with_lines()
        invoice = create_invoice_for_orders([o1, o2], self.tenant)

        self.assertIsNotNone(invoice.id)
        o1.refresh_from_db()
        o2.refresh_from_db()
        self.assertEqual(o1.invoice_id, invoice.id)
        self.assertEqual(o2.invoice_id, invoice.id)

    def test_multi_order_has_order_headers(self) -> None:
        """Meerdere orders: line_items bevat order_header entries."""
        o1 = self._create_order_with_lines()
        o2 = self._create_order_with_lines()
        invoice = create_invoice_for_orders([o1, o2], self.tenant)

        headers = [i for i in invoice.line_items if i.get("type") == "order_header"]
        self.assertEqual(len(headers), 2)
        # Refresh to get order_number assigned by DB
        o1.refresh_from_db()
        o2.refresh_from_db()
        order_numbers = {h["order_number"] for h in headers}
        self.assertIn(o1.order_number, order_numbers)
        self.assertIn(o2.order_number, order_numbers)

    def test_multi_order_items_have_order_reference(self) -> None:
        """Meerdere orders: reguliere items hebben order_reference."""
        o1 = self._create_order_with_lines()
        o2 = self._create_order_with_lines()
        invoice = create_invoice_for_orders([o1, o2], self.tenant)

        regular_items = [i for i in invoice.line_items if i.get("type") != "order_header"]
        for item in regular_items:
            self.assertIn("order_reference", item)

    def test_order_header_format(self) -> None:
        """order_header bevat type, order_number, order_date, order_total."""
        o1 = self._create_order_with_lines()
        o2 = self._create_order_with_lines()
        invoice = create_invoice_for_orders([o1, o2], self.tenant)

        headers = [i for i in invoice.line_items if i.get("type") == "order_header"]
        for header in headers:
            self.assertEqual(header["type"], "order_header")
            self.assertIn("order_number", header)
            self.assertIn("order_date", header)
            self.assertIn("order_total", header)

    # --- Single order (wrapper backwards compatibility) ---

    def test_single_order_no_header(self) -> None:
        """1 order: GEEN order_header (backwards compatible)."""
        o = self._create_order_with_lines()
        invoice = create_invoice_for_orders([o], self.tenant)

        headers = [i for i in invoice.line_items if i.get("type") == "order_header"]
        self.assertEqual(len(headers), 0)
        for item in invoice.line_items:
            self.assertNotIn("order_reference", item)

    def test_wrapper_delegates_correctly(self) -> None:
        """create_invoice_for_order delegeert naar create_invoice_for_orders."""
        o = self._create_order_with_lines()
        invoice = create_invoice_for_order(o, self.tenant)

        self.assertIsNotNone(invoice.id)
        o.refresh_from_db()
        self.assertEqual(o.invoice_id, invoice.id)
        # Geen order_header bij 1 order
        headers = [i for i in invoice.line_items if i.get("type") == "order_header"]
        self.assertEqual(len(headers), 0)

    # --- Validation ---

    def test_mixed_customers_rejected(self) -> None:
        """Orders van verschillende klanten -> InvoiceValidationError."""
        other_customer = Customer.objects.create(
            tenant=self.tenant, name="Andere Klant", email="ander@example.com"
        )
        o1 = self._create_order_with_lines()
        o2 = self._create_order_with_lines(customer=other_customer)

        with self.assertRaises(InvoiceValidationError) as ctx:
            create_invoice_for_orders([o1, o2], self.tenant)
        self.assertIn("dezelfde klant", str(ctx.exception))

    def test_already_invoiced_rejected(self) -> None:
        """Order met bestaande invoice -> InvoiceValidationError (race-safe)."""
        o1 = self._create_order_with_lines()
        o2 = self._create_order_with_lines()
        create_invoice_for_orders([o1], self.tenant)
        o1.refresh_from_db()

        with self.assertRaises(InvoiceValidationError) as ctx:
            create_invoice_for_orders([o1, o2], self.tenant)
        self.assertIn("al een factuur", str(ctx.exception))

    def test_double_invoicing_prevented(self) -> None:
        """Dezelfde order twee keer factureren -> InvoiceValidationError."""
        o = self._create_order_with_lines()
        create_invoice_for_orders([o], self.tenant)
        o.refresh_from_db()

        with self.assertRaises(InvoiceValidationError):
            create_invoice_for_orders([o], self.tenant)

    def test_empty_orders_rejected(self) -> None:
        """Lege orders list -> InvoiceValidationError."""
        with self.assertRaises(InvoiceValidationError):
            create_invoice_for_orders([], self.tenant)

    # --- Totals & VAT ---

    def _b2b_customer(self) -> Customer:
        """Een zakelijke klant (excl-stand): prijscategorie display_incl_vat=False."""
        wholesale, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="wholesale",
            defaults={"name": "Wholesale", "display_incl_vat": False},
        )
        return Customer.objects.create(
            tenant=self.tenant,
            name="Zakelijk",
            email="zakelijk@example.com",
            price_category=wholesale,
        )

    def test_multi_order_vat_per_rate_over_whole_invoice(self) -> None:
        """B2B-verzamelfactuur: per tarief over de HELE factuur, niet per order.

        o1: 411,78 @ 9%, o2: 0,61 @ 9%. Per-regel/per-order afgerond zou
        37,06 + 0,05 = 37,11 geven; per tarief over het totaal (excl-stand)
        is 412,39 * 9% = 37,1151 -> 37,12. De centrale module geeft 37,12.
        """
        b2b = self._b2b_customer()
        o1 = self._create_order(total=Decimal("448.84"), customer=b2b)
        OrderLine.objects.create(
            order=o1,
            product=self.product,
            quantity=1,
            unit_price=Decimal("411.78"),
            total_price=Decimal("411.78"),
            total_tax=Decimal("37.06"),
            tax_rate=Decimal("0.0900"),
        )
        o2 = self._create_order(total=Decimal("0.66"), customer=b2b)
        OrderLine.objects.create(
            order=o2,
            product=self.product,
            quantity=1,
            unit_price=Decimal("0.61"),
            total_price=Decimal("0.61"),
            total_tax=Decimal("0.05"),
            tax_rate=Decimal("0.0900"),
        )

        invoice = create_invoice_for_orders([o1, o2], self.tenant)

        self.assertEqual(invoice.total_excl_vat, Decimal("412.39"))
        self.assertEqual(invoice.total_vat, Decimal("37.12"))  # niet 37.11
        self.assertEqual(invoice.total_incl_vat, Decimal("449.51"))
        self.assertEqual(len(invoice.vat_breakdown), 1)
        self.assertEqual(Decimal(invoice.vat_breakdown[0]["amount"]), Decimal("37.12"))

    def test_b2c_webshop_invoice_keeps_paid_total(self) -> None:
        """B2C-webshopfactuur (incl-stand): een EUR 2,00-regel blijft 2,00.

        Regel met unit_price_incl gezet = B2C. De factuur haalt de btw uit
        de incl (1,83 + 0,17 = 2,00) -> btw 0,17, totaal 2,00, NIET 1,99/0,16.
        """
        order = self._create_order(total=Decimal("2.00"))  # self.customer = retail/B2C
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.834862"),
            unit_price_incl=Decimal("2.00"),  # markeert B2C
            total_price=Decimal("1.83"),
            total_tax=Decimal("0.17"),
            tax_rate=Decimal("0.0900"),
        )

        invoice = create_invoice_for_order(order, tenant=self.tenant)

        self.assertEqual(invoice.total_incl_vat, Decimal("2.00"))  # niet 1.99
        self.assertEqual(invoice.total_vat, Decimal("0.17"))  # niet 0.16
        self.assertEqual(invoice.total_excl_vat, Decimal("1.83"))
        self.assertEqual(Decimal(invoice.vat_breakdown[0]["amount"]), Decimal("0.17"))

    def test_mixed_rates_single_order_three_buckets(self) -> None:
        """Gemengd 9% + 21% + 0%: drie buckets, geen deling door nul, invariant."""
        order = self._create_order()
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("100.00"),
            total_price=Decimal("100.00"),
            total_tax=Decimal("9.00"),
            tax_rate=Decimal("0.0900"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.shipping_product,
            quantity=1,
            unit_price=Decimal("50.00"),
            total_price=Decimal("50.00"),
            total_tax=Decimal("10.50"),
            tax_rate=Decimal("0.2100"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("30.00"),
            total_price=Decimal("30.00"),
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0.0000"),
        )

        invoice = create_invoice_for_order(order, tenant=self.tenant)

        amounts = {b["rate"]: Decimal(b["amount"]) for b in invoice.vat_breakdown}
        self.assertEqual(len(invoice.vat_breakdown), 3)
        self.assertEqual(amounts["0.0900"], Decimal("9.00"))
        self.assertEqual(amounts["0.2100"], Decimal("10.50"))
        self.assertEqual(amounts["0.0000"], Decimal("0.00"))
        self.assertEqual(invoice.total_excl_vat, Decimal("180.00"))
        self.assertEqual(invoice.total_vat, Decimal("19.50"))
        breakdown_sum = sum(Decimal(b["amount"]) for b in invoice.vat_breakdown)
        self.assertEqual(breakdown_sum, invoice.total_vat)

    def test_multi_order_vat_breakdown_aggregated(self) -> None:
        """VAT breakdown: per tarief samenvoegen over orders."""
        o1 = self._create_order_with_lines()
        o2 = self._create_order_with_lines()
        invoice = create_invoice_for_orders([o1, o2], self.tenant)

        self.assertEqual(len(invoice.vat_breakdown), 1)
        vat = invoice.vat_breakdown[0]
        self.assertEqual(vat["rate"], "0.0900")
        # 2 orders each with base=10.00 and amount=0.90
        self.assertEqual(Decimal(vat["base"]), Decimal("20.00"))
        self.assertEqual(Decimal(vat["amount"]), Decimal("1.80"))

    # --- Due date ---

    def test_due_date_from_order_payment_term_days(self) -> None:
        """Due date: order.payment_term_days overschrijft BrandKit."""
        o = self._create_order_with_lines(payment_term_days=30)
        invoice = create_invoice_for_orders([o], self.tenant)

        expected = date.today() + timedelta(days=30)
        self.assertEqual(invoice.due_date, expected)

    def test_due_date_fallback_brandkit(self) -> None:
        """Due date: geen order.payment_term_days -> BrandKit (14 dagen)."""
        o = self._create_order_with_lines()
        invoice = create_invoice_for_orders([o], self.tenant)

        expected = date.today() + timedelta(days=14)
        self.assertEqual(invoice.due_date, expected)


# ============================================================
# Tax rate resolution tests
# ============================================================


class ResolveTaxRateTest(InvoiceServiceTestBase):
    """Tests for _resolve_tax_rate."""

    def test_resolve_tax_rate_from_orderline(self) -> None:
        """orderline.tax_rate=0.0900 -> retourneert 0.0900."""
        order = self._create_order()
        line = OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            tax_rate=Decimal("0.0900"),
        )
        result = _resolve_tax_rate(line)
        self.assertEqual(result, Decimal("0.0900"))

    def test_resolve_tax_rate_fallback_vat_category(self) -> None:
        """orderline.tax_rate=None -> fallback naar product.vat_category.rate."""
        order = self._create_order()
        line = OrderLine.objects.create(
            order=order,
            product=self.product,  # vat_category=laag (0.09)
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            tax_rate=None,
        )
        # Zorg dat select_related geladen is
        line = OrderLine.objects.select_related("product__vat_category").get(pk=line.pk)
        result = _resolve_tax_rate(line)
        self.assertEqual(result, self.vat_laag.rate)

    def test_resolve_tax_rate_no_rate_raises(self) -> None:
        """Beide None -> InvoiceValidationError."""
        product_no_vat = Product.objects.create(
            tenant=self.tenant,
            name="Product Zonder BTW",
            sku="NOVAT-001",
            is_active=True,
            vat_category=None,
        )
        order = self._create_order()
        line = OrderLine.objects.create(
            order=order,
            product=product_no_vat,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            tax_rate=None,
        )
        line = OrderLine.objects.select_related("product__vat_category").get(pk=line.pk)
        with self.assertRaises(InvoiceValidationError):
            _resolve_tax_rate(line)


# ============================================================
# Snapshot schema validation tests
# ============================================================


class ValidateSnapshotSchemaTest(InvoiceServiceTestBase):
    """Tests for _validate_snapshot_schema."""

    def _valid_line_items(self) -> list[dict[str, Any]]:
        return [
            {
                "product_name": "Brood",
                "quantity": 2,
                "unit_price": "5.00",
                "tax_rate": "0.0900",
                "line_total": "10.00",
                "line_tax": "0.90",
                "is_shipping": False,
            }
        ]

    def _valid_vat_breakdown(self) -> list[dict[str, Any]]:
        return [{"rate": "0.0900", "rate_display": "9%", "base": "10.00", "amount": "0.90"}]

    def _valid_recipient(self) -> dict[str, Any]:
        return {
            "company": "",
            "person": "Test",
            "email": "test@test.nl",
            "phone": "",
            "address_lines": [],
            "vat_id": "",
            "kvk_number": "",
        }

    def test_validate_snapshot_schema_happy(self) -> None:
        """Correcte structuur -> geen error."""
        _validate_snapshot_schema(
            self._valid_line_items(),
            self._valid_vat_breakdown(),
            self._valid_recipient(),
        )

    def test_validate_snapshot_schema_missing_key(self) -> None:
        """line_item zonder 'tax_rate' key -> InvoiceValidationError."""
        items = self._valid_line_items()
        del items[0]["tax_rate"]

        with self.assertRaises(InvoiceValidationError) as ctx:
            _validate_snapshot_schema(
                items,
                self._valid_vat_breakdown(),
                self._valid_recipient(),
            )
        self.assertIn("tax_rate", str(ctx.exception))


# ============================================================
# Regenerate PDF tests
# ============================================================


class RegeneratePdfTest(TempMediaMixin, InvoiceServiceTestBase):
    """Tests for regenerate_invoice_pdf stub."""

    def _create_invoice(self) -> Invoice:
        order = self._create_order_with_lines()
        return create_invoice_for_order(order, tenant=self.tenant)

    def test_regenerate_pdf_no_existing(self) -> None:
        """has_pdf=False -> gaat door tot NotImplementedError."""
        invoice = self._create_invoice()
        self.assertFalse(invoice.has_pdf)
        with self.assertRaises(NotImplementedError):
            regenerate_invoice_pdf(invoice)

    def test_regenerate_pdf_already_exists(self) -> None:
        """has_pdf=True -> InvoicePDFError."""
        invoice = self._create_invoice()
        invoice.pdf_file = SimpleUploadedFile("test.pdf", b"PDF")
        invoice.pdf_generated_at = timezone.now()
        invoice.save()

        with self.assertRaises(InvoicePDFError):
            regenerate_invoice_pdf(invoice)
