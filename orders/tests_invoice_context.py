"""Tests for invoice_context.py."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.exceptions import InvoiceValidationError
from core.models import Tenant
from customers.models import Customer
from orders.invoice_context import build_invoice_context
from orders.models import Invoice, Order, OrderLine
from orders.services.invoice_service import create_invoice_for_order, create_invoice_for_orders
from payments.models import Payment
from products.models import PriceCategory, Product, VatCategory

# Keys die het contract vereist
EXPECTED_CONTEXT_KEYS = {
    # Factuur meta
    "invoice_number",
    "invoice_date",
    "due_date",
    "invoice_status",
    "order_numbers",
    # Bedrijfsblok
    "tenant_name",
    "tenant_address",
    "tenant_postcode",
    "tenant_city",
    "tenant_phone",
    "tenant_email",
    # Klantblok
    "recipient_company",
    "recipient_person",
    "recipient_email",
    "recipient_phone",
    "recipient_address_lines",
    "recipient_vat_id",
    "recipient_kvk_number",
    # Orderregels
    "invoice_lines",
    # Prijsopbouw
    "subtotal_excl_vat",
    "vat_lines",
    "shipping_amount",
    "total_incl_vat",
    # Betaalblok
    "payment_is_paid",
    "payment_method_display",
    "payment_status_display",
    "mollie_payment_id",
    "paid_at",
    "payment_link_url",
    # Wettelijke footer
    "legal_kvk",
    "legal_btw",
    "legal_iban",
}


class InvoiceContextTestBase(TestCase):
    """Shared setup for invoice context tests."""

    def setUp(self) -> None:
        cache.clear()
        self.tenant = Tenant.load()
        self.tenant.name = "Test Bakkerij"
        self.tenant.slug = "test-bakkerij"
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.invoice_prefix = "TST"
        self.tenant.company_address = "Bakstraat 1"
        self.tenant.company_postcode = "1234 AB"
        self.tenant.company_city = "Broodstad"
        self.tenant.company_phone = "020-1234567"
        self.tenant.notification_email = "info@bakkerij.nl"
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.app_title = "Test Bakkerij"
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

    def _create_order_with_lines(self, **order_kwargs: Any) -> Order:
        """Helper: order met standaard orderlines."""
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
        defaults.update(order_kwargs)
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

    def _create_invoice_via_service(self, **order_kwargs: Any) -> Invoice:
        """Helper: maak invoice via service."""
        order = self._create_order_with_lines(**order_kwargs)
        return create_invoice_for_order(order, tenant=self.tenant)


# ============================================================
# Happy path + contract tests
# ============================================================


class ContextHappyPathTest(InvoiceContextTestBase):
    """Tests for build_invoice_context happy path."""

    def test_context_happy_path(self) -> None:
        """Retourneert dict zonder error."""
        invoice = self._create_invoice_via_service()
        ctx = build_invoice_context(invoice)
        self.assertIsInstance(ctx, dict)

    def test_context_contract_keys(self) -> None:
        """Alle verwachte keys aanwezig in dict."""
        invoice = self._create_invoice_via_service()
        ctx = build_invoice_context(invoice)

        missing = EXPECTED_CONTEXT_KEYS - set(ctx.keys())
        self.assertEqual(missing, set(), f"Ontbrekende keys: {missing}")

    def test_context_uses_invoice_snapshots(self) -> None:
        """Totalen, line_items, vat_breakdown, recipient uit Invoice velden."""
        invoice = self._create_invoice_via_service()
        ctx = build_invoice_context(invoice)

        # subtotal_excl_vat = autoritatieve grondslag min verzending
        shipping = sum(
            Decimal(li["line_total"]) for li in invoice.line_items if li.get("is_shipping")
        )
        self.assertEqual(ctx["subtotal_excl_vat"], str(invoice.total_excl_vat - Decimal(shipping)))
        self.assertEqual(ctx["total_incl_vat"], str(invoice.total_incl_vat))
        self.assertEqual(ctx["invoice_lines"], invoice.line_items)
        self.assertEqual(ctx["vat_lines"], invoice.vat_breakdown)
        self.assertEqual(ctx["recipient_person"], invoice.recipient_snapshot["person"])

    def test_context_does_not_query_orderlines(self) -> None:
        """Context builder queryt geen OrderLine tabel."""
        invoice = self._create_invoice_via_service()

        # Prefetch invoice + tenant + orders to avoid counting those
        invoice = (
            Invoice.objects.select_related("tenant").prefetch_related("orders").get(pk=invoice.pk)
        )

        # Expected queries: orders+customer (select_related in context),
        # Tenant lookup, Payment query, en wat er op de factuur al betaald is (factuur_saldo).
        # NOT OrderLine.
        with self.assertNumQueries(3):
            build_invoice_context(invoice)

    def test_context_amounts_are_strings(self) -> None:
        """subtotal_excl_vat, total_incl_vat, shipping_amount zijn strings."""
        invoice = self._create_invoice_via_service()
        ctx = build_invoice_context(invoice)

        self.assertIsInstance(ctx["subtotal_excl_vat"], str)
        self.assertIsInstance(ctx["total_incl_vat"], str)
        self.assertIsInstance(ctx["shipping_amount"], str)

    def test_context_invoice_status_in_context(self) -> None:
        """invoice_status key aanwezig met correcte waarde."""
        invoice = self._create_invoice_via_service()
        ctx = build_invoice_context(invoice)

        self.assertEqual(ctx["invoice_status"], "draft")


# ============================================================
# Shipping tests
# ============================================================


class ContextShippingTest(InvoiceContextTestBase):
    """Tests for shipping amount in context."""

    def test_context_shipping_from_line_items(self) -> None:
        """shipping_amount uit line_item met is_shipping=True."""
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
        ctx = build_invoice_context(invoice)

        self.assertEqual(ctx["shipping_amount"], "5.95")

    def test_context_shipping_verzamelfactuur_telt_alle_verzendregels(self) -> None:
        """Twee orders met elk 2,29 verzending: het totalenblok toont 4,58, niet 2,29."""
        orders = []
        for _ in range(2):
            order = self._create_order_with_lines()
            OrderLine.objects.create(
                order=order,
                product=self.shipping_product,
                quantity=1,
                unit_price=Decimal("2.29"),
                total_price=Decimal("2.29"),
                total_tax=Decimal("0.21"),
                tax_rate=Decimal("0.0900"),
            )
            orders.append(order)
        invoice = create_invoice_for_orders(orders, tenant=self.tenant)
        ctx = build_invoice_context(invoice)

        self.assertEqual(ctx["shipping_amount"], "4.58")

    def test_context_no_shipping(self) -> None:
        """Geen is_shipping regel -> shipping_amount = '0.00'."""
        invoice = self._create_invoice_via_service()
        ctx = build_invoice_context(invoice)

        self.assertEqual(ctx["shipping_amount"], "0.00")


# ============================================================
# Validation error tests
# ============================================================


class ContextValidationTest(InvoiceContextTestBase):
    """Tests for context builder validation errors."""

    def _create_raw_invoice(self, **kwargs: Any) -> Invoice:
        """Maak invoice direct (niet via service) voor edge case tests."""
        defaults: dict[str, Any] = {
            "invoice_number": "TST-2026-9999",
            "tenant": self.tenant,
            "invoice_date": date.today(),
            "due_date": date.today() + timedelta(days=14),
            "total_excl_vat": Decimal("10.00"),
            "total_vat": Decimal("0.90"),
            "total_incl_vat": Decimal("10.90"),
            "line_items": [
                {
                    "product_name": "Brood",
                    "quantity": 2,
                    "unit_price": "5.00",
                    "tax_rate": "0.0900",
                    "line_total": "10.00",
                    "line_tax": "0.90",
                    "is_shipping": False,
                }
            ],
            "vat_breakdown": [
                {"rate": "0.0900", "rate_display": "9%", "base": "10.00", "amount": "0.90"}
            ],
            "recipient_snapshot": {
                "company": "",
                "person": "Test",
                "email": "test@test.nl",
                "phone": "",
                "address_lines": [],
                "vat_id": "",
                "kvk_number": "",
            },
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def test_context_no_orders_error(self) -> None:
        """Invoice zonder orders -> InvoiceValidationError."""
        invoice = self._create_raw_invoice()
        # Geen order gekoppeld
        with self.assertRaises(InvoiceValidationError) as ctx:
            build_invoice_context(invoice)
        self.assertIn("geen gekoppelde orders", str(ctx.exception))

    def test_context_empty_line_items_error(self) -> None:
        """line_items=[] -> InvoiceValidationError."""
        invoice = self._create_raw_invoice(line_items=[])
        # Koppel een order
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            invoice=invoice,
        )
        with self.assertRaises(InvoiceValidationError) as ctx:
            build_invoice_context(invoice)
        self.assertIn("lege line_items", str(ctx.exception))

    def test_context_empty_recipient_error(self) -> None:
        """recipient_snapshot={} -> InvoiceValidationError."""
        invoice = self._create_raw_invoice(recipient_snapshot={})
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            invoice=invoice,
        )
        with self.assertRaises(InvoiceValidationError) as ctx:
            build_invoice_context(invoice)
        self.assertIn("lege recipient_snapshot", str(ctx.exception))

    def test_context_missing_kvk_error(self) -> None:
        """Tenant zonder kvk -> InvoiceValidationError."""
        self.tenant.kvk_number = ""
        self.tenant.save()

        invoice = self._create_raw_invoice()
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            invoice=invoice,
        )
        with self.assertRaises(InvoiceValidationError) as ctx:
            build_invoice_context(invoice)
        self.assertIn("kvk_number", str(ctx.exception))


# ============================================================
# Payment context tests
# ============================================================


class ContextPaymentTest(InvoiceContextTestBase):
    """Tests for payment block in context."""

    def test_context_payment_mollie_paid(self) -> None:
        """Payment record (status='paid') -> payment_method_display, mollie_payment_id."""
        order = self._create_order_with_lines(payment_method="mollie")
        invoice = create_invoice_for_order(order, tenant=self.tenant)

        # Maak een paid Payment
        Payment.objects.create(
            order=order,
            mollie_payment_id="tr_test123",
            status="paid",
            amount=Decimal("10.90"),
            method="ideal",
            paid_at=timezone.now(),
        )

        ctx = build_invoice_context(invoice)
        self.assertEqual(ctx["payment_method_display"], "iDEAL")
        self.assertEqual(ctx["payment_status_display"], "Betaald")
        self.assertIs(ctx["payment_is_paid"], True)
        self.assertEqual(ctx["mollie_payment_id"], "tr_test123")
        self.assertIsNotNone(ctx["paid_at"])

    def test_subtotaal_en_btw_sluiten_op_het_totaal_ook_als_de_regels_een_cent_schelen(
        self,
    ) -> None:
        # KRS-2026-0149: vier regels incl. btw, per regel afgerond excl 48,16, maar
        # de grondslag van de factuur is 52,50 - 4,33 = 48,17.
        invoice = self._create_invoice_via_service()
        invoice.line_items = [
            {
                "product_name": n,
                "quantity": 1,
                "unit_price": t,
                "tax_rate": "0.0900",
                "line_total": t,
                "line_tax": x,
                "is_shipping": False,
            }
            for n, t, x in [
                ("A", "12.84", "1.16"),
                ("B", "17.89", "1.61"),
                ("C", "10.09", "0.91"),
                ("D", "7.34", "0.66"),
            ]
        ]
        invoice.total_excl_vat = Decimal("48.17")
        invoice.total_vat = Decimal("4.33")
        invoice.total_incl_vat = Decimal("52.50")
        invoice.vat_breakdown = [
            {"rate": "0.0900", "rate_display": "9%", "base": "48.17", "amount": "4.33"}
        ]

        ctx = build_invoice_context(invoice)

        subtotaal = Decimal(ctx["subtotal_excl_vat"])
        btw = sum(Decimal(v["amount"]) for v in ctx["vat_lines"])
        self.assertEqual(subtotaal, Decimal("48.17"))
        self.assertEqual(subtotaal + Decimal(ctx["shipping_amount"]) + btw, Decimal("52.50"))

    def test_webshop_plus_pin_aan_de_balie_toont_beide_betaalwijzen_met_bedrag(self) -> None:
        order = self._create_order_with_lines(payment_method="mollie")
        invoice = create_invoice_for_order(order, tenant=self.tenant)
        eerder = timezone.now() - timedelta(days=3)
        Payment.objects.create(
            order=order,
            mollie_payment_id="tr_web",
            status="paid",
            amount=Decimal("6.00"),
            method="ideal",
            paid_at=eerder,
        )
        Payment.objects.create(
            order=order,
            mollie_payment_id="tr_pin",
            status="paid",
            amount=Decimal("4.90"),
            method="pointofsale",
            paid_at=timezone.now(),
        )

        ctx = build_invoice_context(invoice)
        self.assertEqual(ctx["payment_method_display"], "iDEAL € 6,00 + Pin € 4,90")
        self.assertEqual(ctx["mollie_payment_id"], "tr_pin")

    def test_context_payment_on_account(self) -> None:
        """order.payment_method='on_account' -> 'Op rekening', geen Mollie ID."""
        invoice = self._create_invoice_via_service(payment_method="on_account")
        ctx = build_invoice_context(invoice)

        self.assertEqual(ctx["payment_method_display"], "Op rekening")
        self.assertIs(ctx["payment_is_paid"], False)
        self.assertIsNone(ctx["mollie_payment_id"])

    def test_context_payment_cod(self) -> None:
        """order.payment_method='cod' -> 'Contant/pin'."""
        invoice = self._create_invoice_via_service(payment_method="cod")
        ctx = build_invoice_context(invoice)

        self.assertEqual(ctx["payment_method_display"], "Contant/pin")

    def test_context_payment_link_url(self) -> None:
        """invoice.payment_link_url ingevuld -> in context."""
        invoice = self._create_invoice_via_service()
        invoice.payment_link_url = "https://pay.mollie.com/test123"
        invoice.save()

        ctx = build_invoice_context(invoice)
        self.assertEqual(ctx["payment_link_url"], "https://pay.mollie.com/test123")


# ============================================================
# Legal footer + tenant live tests
# ============================================================


class ContextLegalFooterTest(InvoiceContextTestBase):
    """Tests for legal footer and tenant live data."""

    def test_context_legal_footer_fields(self) -> None:
        """legal_kvk, legal_btw, legal_iban in context."""
        invoice = self._create_invoice_via_service()
        ctx = build_invoice_context(invoice)

        self.assertEqual(ctx["legal_kvk"], "12345678")
        self.assertEqual(ctx["legal_btw"], "NL123456789B01")
        self.assertEqual(ctx["legal_iban"], "NL91ABNA0417164300")

    def test_context_tenant_live(self) -> None:
        """Wijzig tenant naam na factuur-aanmaak -> context toont nieuwe naam."""
        invoice = self._create_invoice_via_service()

        # Wijzig tenant na factuur-aanmaak
        self.tenant.name = "Nieuwe Naam Bakkerij"
        self.tenant.save()

        # Refresh invoice om gecachte tenant FK te verversen
        invoice.refresh_from_db()

        ctx = build_invoice_context(invoice)
        self.assertEqual(ctx["tenant_name"], "Nieuwe Naam Bakkerij")


# ============================================================
# Tenant isolation tests
# ============================================================


class ContextTenantIsolationTest(TestCase):
    """Regression: invoice context must use BrandKit of invoice's own tenant."""

    def setUp(self) -> None:
        cache.clear()

        # Tenant 1 (pk=1)
        self.tenant_1 = Tenant.load()
        self.tenant_1.name = "De Korenschoof"
        self.tenant_1.slug = "de-korenschoof"
        self.tenant_1.kvk_number = "11111111"
        self.tenant_1.btw_number = "NL111111111B01"
        self.tenant_1.iban = "NL91ABNA0417164300"
        self.tenant_1.invoice_prefix = "KRS"
        self.tenant_1.save()

        self.brandkit_1 = BrandKit.load(self.tenant_1)
        self.brandkit_1.invoice_payment_terms_days = 14
        self.brandkit_1.save()

        # Tenant 2
        self.tenant_2 = Tenant.objects.create(
            name="De Korenschoof",
            slug="de-gouden-aar",
            domain="demo-backoffice.madeflow.nl",
            kvk_number="22222222",
            btw_number="NL222222222B01",
            iban="NL02RABO0123456789",
            invoice_prefix="DGA",
            company_address="Graanweg 5",
            company_postcode="5678 CD",
            company_city="Meelstad",
        )

        self.brandkit_2 = BrandKit.load(self.tenant_2)
        self.brandkit_2.invoice_payment_terms_days = 30
        self.brandkit_2.save()

        # PriceCategory nodig voor Customer.save() auto-assign
        PriceCategory.objects.create(tenant=self.tenant_2, name="Retail", slug="retail")

        # Customer + product op tenant_2
        self.customer_2 = Customer.objects.create(
            tenant=self.tenant_2,
            name="Klant Twee",
            email="klant2@example.com",
        )
        vat_laag, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant_2,
            slug="laag",
            defaults={"name": "Laag", "rate": Decimal("0.0900")},
        )
        self.product_2 = Product.objects.create(
            tenant=self.tenant_2,
            name="Croissant",
            sku="CR001",
            is_active=True,
            vat_category=vat_laag,
        )

    def tearDown(self) -> None:
        cache.clear()

    def test_invoice_context_uses_correct_tenant_brandkit(self) -> None:
        """BrandKit must come from invoice.tenant, not default pk=1."""
        order = Order.objects.create(
            tenant=self.tenant_2,
            customer=self.customer_2,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("6.00"),
            payment_method="on_account",
            billing_name="Klant Twee",
            billing_email="klant2@example.com",
            billing_address_1="Broodlaan 2",
            billing_postcode="5678 CD",
            billing_city="Meelstad",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_2,
            quantity=2,
            unit_price=Decimal("3.00"),
            total_price=Decimal("6.00"),
            total_tax=Decimal("0.54"),
            tax_rate=Decimal("0.0900"),
        )
        invoice = create_invoice_for_order(order, tenant=self.tenant_2)

        ctx = build_invoice_context(invoice)

        # Must be tenant_2's 30 days, NOT tenant_1's 14 days
        self.assertEqual(ctx["payment_terms_days"], 30)
        # Legal footer must be tenant_2's data
        self.assertEqual(ctx["legal_kvk"], "22222222")
        self.assertEqual(ctx["legal_btw"], "NL222222222B01")
        self.assertEqual(ctx["legal_iban"], "NL02RABO0123456789")
