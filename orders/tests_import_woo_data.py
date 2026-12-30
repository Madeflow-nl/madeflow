"""Tests for the import_woo_data management command."""

from __future__ import annotations

import os
import tempfile
from decimal import Decimal

from django.core.management import call_command

from core.test_base import MadeFlowTestCase
from customers.models import Address, Customer
from orders.models import Order, OrderLine
from products.models import Product

# --- CSV content helpers ---

CUSTOMERS_CSV_HEADER = (
    "ID,billing_first_name,billing_last_name,billing_email,"
    "billing_phone,billing_company,billing_address_1,billing_address_2,"
    "billing_postcode,billing_city,billing_country,roles"
)

ORDERS_CSV_HEADER = (
    "order_id,order_number,status,order_date,paid_date,order_total,tax_total,"
    "billing_email,billing_first_name,billing_last_name,billing_phone,"
    "billing_company,billing_address_1,billing_address_2,billing_postcode,"
    "billing_city,billing_country,shipping_first_name,shipping_last_name,"
    "shipping_company,shipping_address_1,shipping_address_2,shipping_postcode,"
    "shipping_city,shipping_country,customer_note,payment_method,"
    "line_item_1,line_item_2"
)


def _write_csv(content: str) -> str:
    """Write CSV content to a temp file and return its path."""
    fd, path = tempfile.mkstemp(suffix=".csv")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(content)
    return path


def _customers_csv(*rows: str) -> str:
    """Build customers CSV content from data rows."""
    return CUSTOMERS_CSV_HEADER + "\n" + "\n".join(rows)


def _orders_csv(*rows: str) -> str:
    """Build orders CSV content from data rows."""
    return ORDERS_CSV_HEADER + "\n" + "\n".join(rows)


LINE_ITEM_1 = (
    "name:Zondagsbrood|product_id:263|sku:0001|quantity:2|total:8.26|sub_total:8.26|tax:0.74"
)
LINE_ITEM_2 = "name:Croissant|product_id:101|sku:0002|quantity:3|total:6.00|sub_total:6.00|tax:0.54"


class ImportWooDataTests(MadeFlowTestCase):
    """Tests for import_woo_data management command."""

    def setUp(self) -> None:
        super().setUp()
        self.customer_row = (
            "1,Jan,Bakker,jan@example.com,+31612345678,Bakkerij Jan,"
            "Broodstraat 1,,1234AB,Amsterdam,NL,customer"
        )
        self.order_row = (
            "1001,1001,completed,2024-06-15 10:30:00,,12.00,1.08,"
            "jan@example.com,Jan,Bakker,+31612345678,"
            "Bakkerij Jan,Broodstraat 1,,1234AB,Amsterdam,NL,"
            "Jan,Bakker,,,,,,,Graag gesneden,cod,"
            f"{LINE_ITEM_1},{LINE_ITEM_2}"
        )

    def _run_import(
        self, customers_content: str, orders_content: str, dry_run: bool = False
    ) -> None:
        """Helper to write CSVs and run the import command."""
        customers_path = _write_csv(customers_content)
        orders_path = _write_csv(orders_content)
        try:
            call_command(
                "import_woo_data",
                tenant=self.tenant.slug,
                customers=customers_path,
                orders=orders_path,
                dry_run=dry_run,
                verbosity=0,
            )
        finally:
            os.unlink(customers_path)
            os.unlink(orders_path)

    def test_happy_path_imports_customer_order_and_lines(self) -> None:
        """Full import: customer, order with 2 lines, and products."""
        self._run_import(
            _customers_csv(self.customer_row),
            _orders_csv(self.order_row),
        )

        # Customer created
        customer = Customer.objects.get(tenant=self.tenant, email="jan@example.com")
        self.assertEqual(customer.name, "Jan Bakker")
        self.assertEqual(customer.phone, "+31612345678")
        self.assertEqual(customer.company_name, "Bakkerij Jan")

        # Billing address created
        addr = Address.objects.get(customer=customer, kind="billing")
        self.assertEqual(addr.address_1, "Broodstraat 1")
        self.assertEqual(addr.city, "Amsterdam")

        # Products created (inactive, archived)
        self.assertEqual(Product.objects.filter(tenant=self.tenant, is_archived=True).count(), 2)
        brood = Product.objects.get(tenant=self.tenant, sku="0001")
        self.assertEqual(brood.name, "Zondagsbrood")
        self.assertFalse(brood.is_active)
        self.assertTrue(brood.is_archived)

        # Order created
        order = Order.objects.get(tenant=self.tenant, import_reference="woo:1001")
        self.assertEqual(order.order_number, "WOO-1001")
        self.assertEqual(order.status, "completed")
        self.assertTrue(order.is_seen)
        self.assertEqual(order.total, Decimal("12.00"))
        self.assertEqual(order.total_tax, Decimal("1.08"))
        self.assertEqual(order.notes, "Graag gesneden")
        self.assertEqual(order.payment_method, "cod")
        self.assertEqual(order.billing_name, "Jan Bakker")
        self.assertEqual(order.billing_city, "Amsterdam")

        # Email idempotency sentinels set
        self.assertIsNotNone(order.confirmation_email_sent_at)
        self.assertIsNotNone(order.bakery_notification_sent_at)
        self.assertIsNotNone(order.review_request_sent_at)
        self.assertIsNotNone(order.checkout_reminder_sent_at)
        self.assertIsNotNone(order.payment_reminder_sent_at)
        self.assertIsNotNone(order.baking_reminder_sent_at)

        # Order lines created
        lines = OrderLine.objects.filter(order=order).order_by("id")
        self.assertEqual(lines.count(), 2)

        line1 = lines[0]
        self.assertEqual(line1.product, brood)
        self.assertEqual(line1.quantity, 2)
        self.assertEqual(line1.total_price, Decimal("8.26"))
        self.assertEqual(line1.total_tax, Decimal("0.74"))
        self.assertEqual(line1.unit_price, Decimal("4.13"))

        line2 = lines[1]
        self.assertEqual(line2.quantity, 3)
        self.assertEqual(line2.total_price, Decimal("6.00"))

    def test_idempotent_no_duplicates_on_rerun(self) -> None:
        """Running the import twice does not create duplicates."""
        csv_customers = _customers_csv(self.customer_row)
        csv_orders = _orders_csv(self.order_row)

        self._run_import(csv_customers, csv_orders)
        self._run_import(csv_customers, csv_orders)

        self.assertEqual(
            Customer.objects.filter(tenant=self.tenant, email="jan@example.com").count(), 1
        )
        self.assertEqual(
            Order.objects.filter(tenant=self.tenant, import_reference="woo:1001").count(), 1
        )

    def test_dry_run_creates_nothing(self) -> None:
        """Dry run reports counts but writes nothing to the database."""
        initial_customers = Customer.objects.filter(tenant=self.tenant).count()
        initial_orders = Order.objects.filter(tenant=self.tenant).count()

        self._run_import(
            _customers_csv(self.customer_row),
            _orders_csv(self.order_row),
            dry_run=True,
        )

        self.assertEqual(Customer.objects.filter(tenant=self.tenant).count(), initial_customers)
        self.assertEqual(Order.objects.filter(tenant=self.tenant).count(), initial_orders)

    def test_skips_administrator_customers(self) -> None:
        """Customers with 'administrator' role are skipped."""
        admin_row = "2,Admin,User,admin@example.com,,,,,,,NL,administrator"
        self._run_import(
            _customers_csv(admin_row),
            _orders_csv(),  # no orders
        )
        self.assertFalse(
            Customer.objects.filter(tenant=self.tenant, email="admin@example.com").exists()
        )

    def test_skips_customers_without_email(self) -> None:
        """Customers without billing_email are skipped."""
        no_email_row = "3,No,Email,,,,,,,,NL,customer"
        self._run_import(
            _customers_csv(no_email_row),
            _orders_csv(),
        )
        # Only the base test customer should exist
        self.assertEqual(Customer.objects.filter(tenant=self.tenant).count(), 1)

    def test_guest_customer_created_from_order(self) -> None:
        """Customers not in customer CSV but present in orders are created as guests."""
        guest_order = (
            "2002,2002,completed,2024-07-01 09:00:00,,5.00,0.45,"
            "guest@example.com,Guest,Buyer,,,,,,,,,,,,,,,,,cod,"
            f"{LINE_ITEM_1},"
        )
        self._run_import(
            _customers_csv(),  # no customers in CSV
            _orders_csv(guest_order),
        )
        guest = Customer.objects.get(tenant=self.tenant, email="guest@example.com")
        self.assertEqual(guest.name, "Guest Buyer")

    def test_non_completed_orders_skipped(self) -> None:
        """Only orders with status=completed are imported."""
        pending_order = (
            "3003,3003,pending,2024-07-01 09:00:00,,5.00,0.45,"
            "jan@example.com,Jan,Bakker,,,,,,,,,,,,,,,,,,cod,"
            f"{LINE_ITEM_1},"
        )
        self._run_import(
            _customers_csv(self.customer_row),
            _orders_csv(pending_order),
        )
        self.assertFalse(
            Order.objects.filter(tenant=self.tenant, import_reference="woo:3003").exists()
        )

    def test_payment_method_mapping(self) -> None:
        """WooCommerce payment methods are mapped correctly."""
        from orders.management.commands.import_woo_data import _map_payment_method

        self.assertEqual(_map_payment_method("cod"), "cod")
        self.assertEqual(_map_payment_method("woocommerce_payments_ideal"), "mollie")
        self.assertEqual(_map_payment_method("bacs"), "cod")
        self.assertEqual(_map_payment_method("unknown_method"), "not_paid")

    def test_parse_line_item_with_tax_data_colons(self) -> None:
        """Line item parser handles tax_data JSON containing colons."""
        from orders.management.commands.import_woo_data import _parse_line_item

        raw = (
            "name:Zondagsbrood|product_id:263|sku:0001|quantity:1|"
            'total:4.13|tax:0.37|tax_data:{"total":{"1":"0.37"}}'
        )
        parsed = _parse_line_item(raw)
        self.assertEqual(parsed["name"], "Zondagsbrood")
        self.assertEqual(parsed["product_id"], "263")
        # partition(':') splits on FIRST colon only, preserving JSON intact
        self.assertEqual(parsed["tax_data"], '{"total":{"1":"0.37"}}')
        # Critical fields parse correctly
        self.assertEqual(parsed["quantity"], "1")
        self.assertEqual(parsed["total"], "4.13")
        self.assertEqual(parsed["tax"], "0.37")

    def test_reuses_active_product_matching_by_sku(self) -> None:
        """Import hergebruikt bestaand actief product met zelfde SKU i.p.v. duplicaat aan te maken."""
        existing = Product.objects.create(
            tenant=self.tenant,
            name="Zondagsbrood",
            sku="0001",
            is_active=True,
            is_archived=False,
            vat_category=self.vat_laag,
        )
        self._run_import(
            _customers_csv(self.customer_row),
            _orders_csv(self.order_row),
        )
        # Geen duplicaat: nog steeds precies één Product met deze SKU
        matches = Product.objects.filter(tenant=self.tenant, sku="0001")
        self.assertEqual(matches.count(), 1)
        self.assertEqual(matches.first(), existing)
        # OrderLine gelinkt aan het actieve product
        line = OrderLine.objects.get(order__import_reference="woo:1001", product=existing)
        self.assertEqual(line.quantity, 2)

    def test_reuses_active_product_matching_by_name_when_sku_differs(self) -> None:
        """Import hergebruikt actief product op naam, ook als platform-SKU afwijkt van woo-SKU."""
        existing = Product.objects.create(
            tenant=self.tenant,
            name="Zondagsbrood",
            sku="SKU-0019",  # platform auto-gen, afwijkt van woo 0001
            is_active=True,
            is_archived=False,
            vat_category=self.vat_laag,
        )
        self._run_import(
            _customers_csv(self.customer_row),
            _orders_csv(self.order_row),
        )
        # Geen nieuwe Zondagsbrood aangemaakt
        zondagsbrood_count = Product.objects.filter(tenant=self.tenant, name="Zondagsbrood").count()
        self.assertEqual(zondagsbrood_count, 1)
        line = OrderLine.objects.get(order__import_reference="woo:1001", product=existing)
        self.assertEqual(line.quantity, 2)

    def test_creates_archived_product_when_no_match_exists(self) -> None:
        """Import maakt nieuw archived product aan als geen bestaande match is."""
        self._run_import(
            _customers_csv(self.customer_row),
            _orders_csv(self.order_row),
        )
        brood = Product.objects.get(tenant=self.tenant, sku="0001")
        self.assertTrue(brood.is_archived)
        self.assertFalse(brood.is_active)

    def test_orderline_tax_rate_uses_vat_category_as_decimal(self) -> None:
        """tax_rate op OrderLine wordt uit product.vat_category.rate gehaald (decimaal)."""
        # Pre-create actief product met vat_category, zodat import dit hergebruikt
        Product.objects.create(
            tenant=self.tenant,
            name="Zondagsbrood",
            sku="0001",
            is_active=True,
            is_archived=False,
            vat_category=self.vat_laag,
        )
        self._run_import(
            _customers_csv(self.customer_row),
            _orders_csv(self.order_row),
        )
        line = OrderLine.objects.get(order__import_reference="woo:1001", product__sku="0001")
        # Decimaal 0.0900, NIET percentage 9.0000
        self.assertEqual(line.tax_rate, Decimal("0.0900"))

    def test_orderline_tax_rate_fallback_is_decimal_not_percentage(self) -> None:
        """Zonder vat_category valt tax_rate terug op (tax/total), decimaal, NIET percentage."""
        # Geen pre-existing product, import maakt archived aan zonder vat_category
        self._run_import(
            _customers_csv(self.customer_row),
            _orders_csv(self.order_row),
        )
        line = OrderLine.objects.get(order__import_reference="woo:1001", product__sku="0001")
        # tax=0.74 / total=8.26 = 0.0896 (decimaal), NIET 8.9588 (percentage)
        assert line.tax_rate is not None
        self.assertLess(line.tax_rate, Decimal("1"))
        self.assertAlmostEqual(line.tax_rate, Decimal("0.0896"), places=4)
