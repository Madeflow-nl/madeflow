"""
Tests for customer models and views.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db.models import ProtectedError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant, TenantStaff
from customers.models import Address, Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import PriceCategory, Product


class TestCustomerPriceCategory(TestCase):
    """Tests for Customer.price_category FK and helper properties."""

    tenant: Tenant
    retail: PriceCategory
    wholesale: PriceCategory

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.retail = PriceCategory.objects.get(slug="retail")
        cls.wholesale = PriceCategory.objects.create(
            name="Wholesale", slug="wholesale", tenant=cls.tenant
        )

    def test_new_customer_defaults_to_retail(self) -> None:
        """Customer zonder expliciete price_category krijgt retail."""
        customer = Customer.objects.create(name="Jan Bakker", tenant=self.tenant)
        customer.refresh_from_db()
        self.assertEqual(customer.price_category, self.retail)
        self.assertFalse(customer.is_business)
        self.assertEqual(customer.effective_price_category_slug, "retail")

    def test_business_customer(self) -> None:
        """Customer met non-retail price_category is zakelijk."""
        customer = Customer.objects.create(
            name="Bakkerij BV", tenant=self.tenant, price_category=self.wholesale
        )
        self.assertTrue(customer.is_business)
        self.assertEqual(customer.effective_price_category_slug, "wholesale")

    def test_display_name_with_company_name(self) -> None:
        """display_name retourneert company_name als die gevuld is."""
        customer = Customer.objects.create(
            name="Jan Bakker",
            company_name="Bakkerij BV",
            tenant=self.tenant,
            price_category=self.retail,
        )
        self.assertEqual(customer.display_name, "Bakkerij BV")

    def test_display_name_without_company_name(self) -> None:
        """display_name retourneert name als company_name leeg is."""
        customer = Customer.objects.create(
            name="Jan Bakker", tenant=self.tenant, price_category=self.retail
        )
        self.assertEqual(customer.display_name, "Jan Bakker")

    def test_is_business_with_company_name_and_retail(self) -> None:
        """Customer met company_name is zakelijk, ook bij retail categorie."""
        customer = Customer.objects.create(
            name="Jan Bakker",
            company_name="Bakkerij BV",
            tenant=self.tenant,
            price_category=self.retail,
        )
        self.assertTrue(customer.is_business)

    def test_is_business_without_company_name_and_retail(self) -> None:
        """Customer zonder company_name en retail categorie is niet zakelijk."""
        customer = Customer.objects.create(
            name="Jan Bakker", tenant=self.tenant, price_category=self.retail
        )
        self.assertFalse(customer.is_business)

    def test_is_business_without_company_name_and_b2b(self) -> None:
        """Customer zonder company_name maar met B2B categorie is zakelijk."""
        customer = Customer.objects.create(
            name="Jan Bakker", tenant=self.tenant, price_category=self.wholesale
        )
        self.assertTrue(customer.is_business)

    def test_protect_on_delete(self) -> None:
        """PriceCategory kan niet verwijderd worden als klanten eraan gekoppeld zijn."""
        cat = PriceCategory.objects.create(name="Temp", slug="temp", tenant=self.tenant)
        Customer.objects.create(name="Test BV", tenant=self.tenant, price_category=cat)
        with self.assertRaises(ProtectedError):
            cat.delete()


class CustomerStatementMatrixTests(TestCase):
    """Tests for the customer statement matrix PDF export."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.client = Client()
        self.user = User.objects.create_user(
            username="matrixuser",
            password="testpass123",
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="matrixuser", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Matrix Customer",
            email="matrix@example.com",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Matrix Product",
            sku="MATRIX-001",
            is_active=True,
        )
        self.location = PickupLocation.objects.create(
            name="Matrix Location",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

    def test_build_customer_order_matrix_data_basic(self) -> None:
        """Matrix data builder should group quantities per order and compute totals."""
        from customers.pdfs.customer_statement_matrix import build_customer_order_matrix_data

        today = date.today()
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        line = OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
        )

        (
            products,
            orders_sorted,
            quantities_by_product_and_order,
            product_unit_price_counts,
            product_line_total_sum,
            order_total_qty,
            order_total_amount,
            grand_total_qty,
            grand_total_amount,
        ) = build_customer_order_matrix_data([order])

        # Products list should contain our product
        self.assertEqual(products, [self.product])

        # Single order in the matrix
        self.assertEqual(orders_sorted, [order])

        # Cell value: quantity for that product/order
        self.assertEqual(
            quantities_by_product_and_order[self.product.id][order.id],
            2,
        )

        # Unit price mode matches line_total_incl_vat / qty
        line_total_incl = line.line_total_incl_vat
        unit_price_incl = (line_total_incl / 2).quantize(Decimal("0.01"))
        self.assertIn(unit_price_incl, product_unit_price_counts[self.product.id])

        # Product line total sum == line_total_incl_vat
        self.assertEqual(product_line_total_sum[self.product.id], line_total_incl)

        # Order total qty and amount
        self.assertEqual(order_total_qty[order.id], 2)
        self.assertEqual(order_total_amount[order.id], line_total_incl)

        # Grand totals
        self.assertEqual(grand_total_qty, 2)
        self.assertEqual(grand_total_amount, line_total_incl)

    def test_matrix_grand_total_matches_sum_of_order_totals(self) -> None:
        """Matrix grand_total_amount should equal sum of order totals incl. VAT."""
        from customers.pdfs.customer_statement_matrix import build_customer_order_matrix_data

        today = date.today()

        order1 = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order1,
            product=self.product,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        order2 = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order2,
            product=self.product,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        (
            products,
            orders_sorted,
            quantities_by_product_and_order,
            product_unit_price_counts,
            product_line_total_sum,
            order_total_qty,
            order_total_amount,
            grand_total_qty,
            grand_total_amount,
        ) = build_customer_order_matrix_data([order1, order2])

        sum_order_totals = sum(order_total_amount.values(), Decimal("0.00"))
        self.assertEqual(grand_total_amount, sum_order_totals)

    def test_sku_sorting_rules(self) -> None:
        """Products should be sorted by SKU: numeric asc, then string, then missing."""
        from customers.pdfs.customer_statement_matrix import build_customer_order_matrix_data

        today = date.today()

        # Create products to exercise sort rules
        product_numeric_small = Product.objects.create(
            tenant=self.tenant,
            name="Numeric 2",
            sku="2",
            is_active=True,
        )
        product_numeric_large = Product.objects.create(
            tenant=self.tenant,
            name="Numeric 10",
            sku="10",
            is_active=True,
        )
        product_string = Product.objects.create(
            tenant=self.tenant,
            name="Alphabetic",
            sku="ABC",
            is_active=True,
        )
        product_missing = Product.objects.create(
            tenant=self.tenant,
            name="No SKU",
            sku="",
            is_active=True,
        )

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

        # Attach one line per product so they all appear in the matrix
        for product in [
            product_missing,
            product_string,
            product_numeric_large,
            product_numeric_small,
        ]:
            OrderLine.objects.create(
                order=order,
                product=product,
                quantity=1,
                unit_price=Decimal("0.00"),
                total_price=Decimal("0.00"),
            )

        products, orders_sorted, _, _, _, _, _, _, _ = build_customer_order_matrix_data([order])

        # Expected order: numeric SKUs, then string, then missing
        # Note: Product.save() auto-generates SKU when empty, so "No SKU"
        # gets "SKU-0001" which sorts after "ABC".
        self.assertEqual(
            [p.sku for p in products],
            ["2", "10", "ABC", "SKU-0001"],
        )

    def test_customer_statement_matrix_view_returns_pdf(self) -> None:
        """Export view should return a PDF response."""
        from datetime import timedelta

        from customers.pdfs.customer_statement_matrix import (
            build_customer_statement_filename,
        )

        today = date.today()
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

        url = reverse("customers:export_statement_matrix", args=[self.customer.id])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Filename should be "<sanitized_name>-periode-<start>-tot-<end>.pdf"
        content_disp = response["Content-Disposition"]
        start_date = today - timedelta(days=14)
        expected_filename = build_customer_statement_filename(self.customer, start_date, today)
        self.assertEqual(content_disp, f'inline; filename="{expected_filename}"')

    def test_company_header_rendering_and_filename_prefers_company(self) -> None:
        """
        When a billing company exists, it should be shown under the person name
        in the PDF header and used in the export filename.
        When no company exists, we fall back to the person name.
        """
        from datetime import timedelta

        from customers.pdfs.customer_statement_matrix import (
            build_customer_statement_filename,
            get_customer_display_company,
        )

        today = date.today()

        # Create billing address with company for the customer
        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_BILLING,
            company="Matrix B.V.",
            address_1="Straat 1",
            postcode="1234AB",
            city="Stad",
            country="NL",
        )

        # Sanity check helper
        display_company = get_customer_display_company(self.customer)
        self.assertEqual(display_company, "Matrix B.V.")

        # Create an order so the export has content
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        url = reverse("customers:export_statement_matrix", args=[self.customer.id])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Filename should now be based on company name
        start_date = today - timedelta(days=14)
        expected_filename = build_customer_statement_filename(self.customer, start_date, today)
        content_disp = response["Content-Disposition"]
        self.assertEqual(content_disp, f'inline; filename="{expected_filename}"')

    def test_statement_zonder_orders_opent_ook_in_een_tabblad(self) -> None:
        """Ook het lege overzicht is inline, met dezelfde bestandsnaam."""
        from customers.pdfs.customer_statement_matrix import (
            build_customer_statement_filename,
        )

        url = reverse("customers:export_statement_matrix", args=[self.customer.id])
        response = self.client.get(f"{url}?start_date=2030-01-01&end_date=2030-01-07")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        expected_filename = build_customer_statement_filename(
            self.customer, date(2030, 1, 1), date(2030, 1, 7)
        )
        self.assertEqual(response["Content-Disposition"], f'inline; filename="{expected_filename}"')


class CustomerSearchTests(TestCase):
    """Tests for customer search autocomplete endpoint."""

    tenant: Tenant
    user: User
    customer1: Customer
    customer2: Customer
    customer3: Customer

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.user = User.objects.create_user(username="testuser", password="testpass")
        TenantStaff.objects.create(user=cls.user, tenant=cls.tenant, role=TenantStaff.ROLE_OWNER)
        cls.customer1 = Customer.objects.create(
            tenant=cls.tenant, name="Jan Bakker", email="jan@bakker.nl", phone="0612345678"
        )
        cls.customer2 = Customer.objects.create(
            tenant=cls.tenant,
            name="PietAnsen",
            email="piet@example.com",
        )
        cls.customer3 = Customer.objects.create(
            tenant=cls.tenant,
            name="Marie de Vries",
            email="marie@vries.example",
        )

    def test_search_requires_login(self) -> None:
        """Search endpoint requires authentication."""
        response = self.client.get(reverse("customers:customer_search"), {"q": "jan"})
        self.assertEqual(response.status_code, 302)  # Redirect to login

    def test_search_short_query_returns_empty(self) -> None:
        """Query shorter than 2 chars returns empty results."""
        self.client.login(username="testuser", password="testpass")
        response = self.client.get(reverse("customers:customer_search"), {"q": "j"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["results"], [])

    def test_search_by_name(self) -> None:
        """Search finds customers by name."""
        self.client.login(username="testuser", password="testpass")
        response = self.client.get(reverse("customers:customer_search"), {"q": "bakker"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["results"][0]["name"], "Jan Bakker")

    def test_search_by_email(self) -> None:
        """Search finds customers by email."""
        self.client.login(username="testuser", password="testpass")
        response = self.client.get(reverse("customers:customer_search"), {"q": "piet@"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["results"][0]["email"], "piet@example.com")

    def test_search_by_phone(self) -> None:
        """Search finds customers by phone."""
        self.client.login(username="testuser", password="testpass")
        response = self.client.get(reverse("customers:customer_search"), {"q": "0612"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["results"][0]["phone"], "0612345678")

    def test_search_by_phone_is_format_ongevoelig(self) -> None:
        """Een ander telefoon-format vindt dezelfde klant (kale abonnee-nummer)."""
        self.client.login(username="testuser", password="testpass")
        # customer1 staat opgeslagen als "0612345678"; deze varianten zijn hetzelfde nummer.
        for variant in ("+31612345678", "0031612345678", "612345678"):
            response = self.client.get(reverse("customers:customer_search"), {"q": variant})
            self.assertEqual(response.status_code, 200, variant)
            phones = [r["phone"] for r in response.json()["results"]]
            self.assertIn("0612345678", phones, f"variant {variant} vond de klant niet")

    def test_search_vindt_opgeslagen_nummer_met_scheidingstekens(self) -> None:
        """Een opgeslagen nummer met streepjes/punten is op cijfers vindbaar."""
        self.client.login(username="testuser", password="testpass")
        Customer.objects.create(
            tenant=self.tenant, name="Punt Klant", email="punt@example.com", phone="06.12.34.56.79"
        )
        response = self.client.get(reverse("customers:customer_search"), {"q": "0612345679"})
        self.assertEqual(response.status_code, 200)
        phones = [r["phone"] for r in response.json()["results"]]
        self.assertIn("06.12.34.56.79", phones)

    def test_search_returns_max_10_results(self) -> None:
        """Search returns at most 10 results."""
        self.client.login(username="testuser", password="testpass")
        # Create 15 customers with same name pattern
        for i in range(15):
            Customer.objects.create(
                tenant=self.tenant, name=f"Test Klant {i}", email=f"test{i}@test.nl"
            )

        response = self.client.get(reverse("customers:customer_search"), {"q": "Test Klant"})
        data = response.json()
        self.assertEqual(len(data["results"]), 10)

    def test_search_returns_shipping_address_when_exists(self) -> None:
        """Search returns shipping address when customer has one."""
        # Create shipping address for customer1
        Address.objects.create(
            customer=self.customer1,
            kind="shipping",
            company="Bakkerij Bakker",
            address_1="Broodstraat 1",
            postcode="1234AB",
            city="Broodstad",
        )
        self.client.login(username="testuser", password="testpass")
        response = self.client.get(reverse("customers:customer_search"), {"q": "bakker"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data["results"]), 1)
        self.assertIsNotNone(data["results"][0]["shipping_address"])
        self.assertEqual(data["results"][0]["shipping_address"]["company"], "Bakkerij Bakker")
        self.assertEqual(data["results"][0]["shipping_address"]["address_1"], "Broodstraat 1")
        self.assertEqual(data["results"][0]["shipping_address"]["city"], "Broodstad")

    def test_search_returns_null_shipping_address_when_missing(self) -> None:
        """Search returns null shipping_address when customer has none."""
        self.client.login(username="testuser", password="testpass")
        response = self.client.get(reverse("customers:customer_search"), {"q": "piet"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data["results"]), 1)
        self.assertIsNone(data["results"][0]["shipping_address"])

    def test_search_falls_back_to_billing_address(self) -> None:
        """Klant met alleen een factuuradres (geen apart verzendadres) levert
        toch een bezorgadres, zodat het order-create scherm niet onterecht
        'Selecteer eerst een klant met bezorgadres' toont."""
        Address.objects.create(
            customer=self.customer1,
            kind="billing",
            company="Boerderij Het Veld",
            address_1="Bosweg 5",
            postcode="4321CD",
            city="Bosdorp",
        )
        self.client.login(username="testuser", password="testpass")
        response = self.client.get(reverse("customers:customer_search"), {"q": "bakker"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data["results"]), 1)
        self.assertIsNotNone(data["results"][0]["shipping_address"])
        self.assertEqual(data["results"][0]["shipping_address"]["company"], "Boerderij Het Veld")
        self.assertEqual(data["results"][0]["shipping_address"]["address_1"], "Bosweg 5")
        self.assertEqual(data["results"][0]["shipping_address"]["city"], "Bosdorp")

    def test_search_by_company_name(self) -> None:
        """Search finds customers by Customer.company_name."""
        self.client.login(username="testuser", password="testpass")
        Customer.objects.create(
            name="Kees Kaas", company_name="Kaasboerderij BV", tenant=self.tenant
        )
        response = self.client.get(reverse("customers:customer_search"), {"q": "Kaasboerderij"})
        data = response.json()
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["results"][0]["company_name"], "Kaasboerderij BV")


class TestCustomerListAPI(TestCase):
    """Tests for the customer list JSON API endpoint."""

    tenant: Tenant
    retail_customer: Customer
    business_customer: Customer
    wholesale: PriceCategory
    user: User

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.user = User.objects.create_user(username="apiuser", password="testpass")
        TenantStaff.objects.create(user=cls.user, tenant=cls.tenant, role=TenantStaff.ROLE_OWNER)
        cls.wholesale = PriceCategory.objects.create(
            name="Wholesale", slug="wholesale", tenant=cls.tenant
        )

        cls.retail_customer = Customer.objects.create(
            tenant=cls.tenant, name="Jan Particulier", email="jan@test.nl", phone="0611111111"
        )
        cls.business_customer = Customer.objects.create(
            tenant=cls.tenant,
            name="Bakkerij BV",
            email="info@bakkerij.nl",
            price_category=cls.wholesale,
            company_name="Bakkerij BV",
        )
        Address.objects.create(
            customer=cls.business_customer,
            kind="billing",
            company="Bakkerij BV",
            address_1="Broodstraat 1",
            postcode="1234AB",
            city="Amsterdam",
            country="NL",
        )

        # Create a pickup location + orders for annotations
        location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=cls.tenant
        )
        today = date.today()
        Order.objects.create(
            tenant=cls.tenant,
            customer=cls.retail_customer,
            pickup_date=today,
            pickup_location=location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        Order.objects.create(
            tenant=cls.tenant,
            customer=cls.retail_customer,
            pickup_date=today - timedelta(days=7),
            pickup_location=location,
            status="completed",
            order_date=timezone.now() - timedelta(days=7),
            total=Decimal("15.00"),
        )

    def setUp(self) -> None:
        self.client.login(username="apiuser", password="testpass")

    def _url(self) -> str:
        return reverse("customers:customer_list_api")

    def test_returns_items_with_annotations(self) -> None:
        """API returns items with order_count, last_order_date, total_spent."""
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("items", data)
        self.assertIn("counts", data)
        self.assertIn("total", data)
        item = next(i for i in data["items"] if i["id"] == self.retail_customer.pk)
        self.assertEqual(item["order_count"], 2)
        self.assertEqual(item["total_spent"], "40.00")
        self.assertIsNotNone(item["last_order_date"])

    def test_tab_filter_alle_returns_non_archived(self) -> None:
        """Default tab toont niet-gearchiveerde klanten."""
        resp = self.client.get(self._url(), {"tab": "alle"})
        data = resp.json()
        ids = [i["id"] for i in data["items"]]
        self.assertIn(self.retail_customer.pk, ids)
        self.assertIn(self.business_customer.pk, ids)

    def test_tab_filter_unknown_falls_back_to_alle(self) -> None:
        """Onbekende tab-waarde valt stil terug op 'alle'."""
        resp = self.client.get(self._url(), {"tab": "evil"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        ids = [i["id"] for i in data["items"]]
        self.assertIn(self.retail_customer.pk, ids)

    def test_tab_filter_met_login_filters_to_customers_with_account(self) -> None:
        """tab=met-login toont alleen klanten met een CustomerAccount."""
        from accounts.models import CustomerAccount

        user_with = User.objects.create_user(username="b2b-login@test.nl")
        self.business_customer.email = "b2b-login@test.nl"
        self.business_customer.save(update_fields=["email"])
        CustomerAccount.objects.create(
            user=user_with,
            customer=self.business_customer,
            tenant=self.tenant,
        )
        resp = self.client.get(self._url(), {"tab": "met-login"})
        data = resp.json()
        ids = [i["id"] for i in data["items"]]
        self.assertIn(self.business_customer.pk, ids)
        self.assertNotIn(self.retail_customer.pk, ids)

    def test_tab_filter_op_rekening_filters_to_allows_on_account(self) -> None:
        """tab=op-rekening toont alleen klanten waarvan account allows_on_account=True."""
        from accounts.models import CustomerAccount

        user_with = User.objects.create_user(username="opr@test.nl")
        self.business_customer.email = "opr@test.nl"
        self.business_customer.save(update_fields=["email"])
        CustomerAccount.objects.create(
            user=user_with,
            customer=self.business_customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        resp = self.client.get(self._url(), {"tab": "op-rekening"})
        data = resp.json()
        ids = [i["id"] for i in data["items"]]
        self.assertEqual(ids, [self.business_customer.pk])

    def test_tab_filter_gearchiveerd_shows_only_archived(self) -> None:
        """tab=gearchiveerd toont alleen klanten met is_archived=True."""
        self.business_customer.is_archived = True
        self.business_customer.save(update_fields=["is_archived"])
        resp = self.client.get(self._url(), {"tab": "gearchiveerd"})
        data = resp.json()
        ids = [i["id"] for i in data["items"]]
        self.assertEqual(ids, [self.business_customer.pk])
        # Reset voor andere tests in class
        self.business_customer.is_archived = False
        self.business_customer.save(update_fields=["is_archived"])

    def test_counts_always_present(self) -> None:
        """Counts voor alle 4 tabs aanwezig, ongeacht actieve tab."""
        resp = self.client.get(self._url(), {"tab": "alle"})
        data = resp.json()
        self.assertIn("alle", data["counts"])
        self.assertIn("met-login", data["counts"])
        self.assertIn("op-rekening", data["counts"])
        self.assertIn("gearchiveerd", data["counts"])
        self.assertEqual(data["counts"]["alle"], 2)
        self.assertEqual(data["counts"]["met-login"], 0)
        self.assertEqual(data["counts"]["op-rekening"], 0)
        self.assertEqual(data["counts"]["gearchiveerd"], 0)

    def test_search_name(self) -> None:
        """Search by name filters results."""
        resp = self.client.get(self._url(), {"search": "Particulier"})
        data = resp.json()
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["id"], self.retail_customer.pk)

    def test_search_company(self) -> None:
        """Search by billing company finds matching customer."""
        resp = self.client.get(self._url(), {"search": "Bakkerij"})
        data = resp.json()
        ids = [i["id"] for i in data["items"]]
        self.assertIn(self.business_customer.pk, ids)

    def test_sort_name_asc(self) -> None:
        """Sort by name ascending."""
        resp = self.client.get(self._url(), {"sort": "name", "order": "asc"})
        data = resp.json()
        names = [i["name"] for i in data["items"]]
        self.assertEqual(names, sorted(names))

    def test_sort_order_count_desc(self) -> None:
        """Sort by order_count descending returns 200."""
        resp = self.client.get(self._url(), {"sort": "order_count", "order": "desc"})
        self.assertEqual(resp.status_code, 200)

    def test_pagination_limit_offset(self) -> None:
        """Pagination with limit and offset."""
        resp = self.client.get(self._url(), {"limit": "1", "offset": "0"})
        data = resp.json()
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["total"], 2)

    def test_is_recent_flag(self) -> None:
        """Customer with order in last 14 days has is_recent=True."""
        resp = self.client.get(self._url())
        data = resp.json()
        item = next(i for i in data["items"] if i["id"] == self.retail_customer.pk)
        self.assertTrue(item["is_recent"])

    def test_is_business_flag(self) -> None:
        """Retail customer has is_business=False, wholesale has True."""
        resp = self.client.get(self._url())
        data = resp.json()
        retail = next(i for i in data["items"] if i["id"] == self.retail_customer.pk)
        business = next(i for i in data["items"] if i["id"] == self.business_customer.pk)
        self.assertFalse(retail["is_business"])
        self.assertTrue(business["is_business"])

    def test_company_from_customer_model(self) -> None:
        """Company field comes from Customer.company_name."""
        resp = self.client.get(self._url())
        data = resp.json()
        business = next(i for i in data["items"] if i["id"] == self.business_customer.pk)
        self.assertEqual(business["company"], "Bakkerij BV")

    def test_search_by_company_name(self) -> None:
        """Search by Customer.company_name finds matching customer."""
        # Create customer with company_name different from name
        c = Customer.objects.create(
            name="Jan Janssen", company_name="Broodjes Express", tenant=self.tenant
        )
        resp = self.client.get(self._url(), {"search": "Broodjes"})
        data = resp.json()
        ids = [i["id"] for i in data["items"]]
        self.assertIn(c.pk, ids)

    def test_sort_by_company(self) -> None:
        """Sort by company returns 200."""
        resp = self.client.get(self._url(), {"sort": "company", "order": "asc"})
        self.assertEqual(resp.status_code, 200)

    def test_requires_login(self) -> None:
        """API requires authentication."""
        self.client.logout()
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 302)


class TestCustomerDeleteAPI(TestCase):
    """Tests for the customer delete API endpoint."""

    user: User

    @classmethod
    def setUpTestData(cls) -> None:
        cls.user = User.objects.create_user(username="deluser", password="testpass")

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.get_or_create(
            user=self.user, tenant=self.tenant, defaults={"role": TenantStaff.ROLE_OWNER}
        )
        self.client.login(username="deluser", password="testpass")

    def test_delete_without_orders(self) -> None:
        """Customer without orders can be deleted."""
        customer = Customer.objects.create(tenant=self.tenant, name="To Delete")
        resp = self.client.post(reverse("customers:customer_delete_api", args=[customer.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Customer.objects.filter(pk=customer.pk).exists())

    def test_delete_with_orders_returns_409(self) -> None:
        """Customer with orders cannot be deleted (409)."""
        customer = Customer.objects.create(tenant=self.tenant, name="Has Orders")
        location = PickupLocation.objects.create(
            name="Loc", type="shop", is_active=True, tenant=self.tenant
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            pickup_date=date.today(),
            pickup_location=location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        resp = self.client.post(reverse("customers:customer_delete_api", args=[customer.pk]))
        self.assertEqual(resp.status_code, 409)
        self.assertTrue(Customer.objects.filter(pk=customer.pk).exists())

    def test_delete_requires_post(self) -> None:
        """Delete endpoint only accepts POST."""
        customer = Customer.objects.create(tenant=self.tenant, name="Test")
        resp = self.client.get(reverse("customers:customer_delete_api", args=[customer.pk]))
        self.assertEqual(resp.status_code, 405)


class TestCustomerListTemplate(TestCase):
    """Tests for the customer list page template."""

    tenant: Tenant
    user: User

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.user = User.objects.create_user(username="tmpluser", password="testpass")
        TenantStaff.objects.create(user=cls.user, tenant=cls.tenant, role=TenantStaff.ROLE_OWNER)

    def setUp(self) -> None:
        self.client.login(username="tmpluser", password="testpass")

    def test_page_loads_with_alpine(self) -> None:
        """Customer list page loads and contains Alpine component."""
        resp = self.client.get(reverse("customers:list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'x-data="customerList"')

    def test_script_included(self) -> None:
        """Page includes customers-list.js."""
        resp = self.client.get(reverse("customers:list"))
        self.assertContains(resp, "customers-list.js")


class TestCustomerDetailAPI(TestCase):
    """Tests for the customer QuickView detail API endpoint."""

    tenant: Tenant
    user: User
    customer: Customer
    location: PickupLocation

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.user = User.objects.create_user(username="qvuser", password="testpass")
        TenantStaff.objects.create(user=cls.user, tenant=cls.tenant, role=TenantStaff.ROLE_OWNER)
        cls.customer = Customer.objects.create(
            tenant=cls.tenant,
            name="QuickView Klant",
            email="qv@test.nl",
            phone="0699999999",
        )
        Address.objects.create(
            customer=cls.customer,
            kind=Address.KIND_BILLING,
            company="QV Bedrijf",
            address_1="Teststraat 1",
            postcode="1234AB",
            city="Teststad",
            country="NL",
        )
        cls.location = PickupLocation.objects.create(
            name="QV Locatie", type="shop", is_active=True, tenant=cls.tenant
        )

    def setUp(self) -> None:
        self.client.login(username="qvuser", password="testpass")

    def _url(self, customer_id: int | None = None) -> str:
        return reverse(
            "customers:customer_detail_api",
            args=[customer_id or self.customer.pk],
        )

    def test_returns_customer_data(self) -> None:
        """API returns customer name, email, and billing address."""
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["name"], "QuickView Klant")
        self.assertEqual(data["email"], "qv@test.nl")
        self.assertEqual(data["phone"], "0699999999")
        self.assertEqual(data["company"], "QV Bedrijf")
        self.assertIsNotNone(data["billing_address"])
        self.assertEqual(data["billing_address"]["city"], "Teststad")

    def test_returns_company_fields(self) -> None:
        """API returns company_name, vat_id, kvk_number."""
        self.customer.company_name = "QV Bedrijf BV"
        self.customer.vat_id = "NL987654321B01"
        self.customer.kvk_number = "87654321"
        self.customer.save()

        resp = self.client.get(self._url())
        data = resp.json()
        self.assertEqual(data["company_name"], "QV Bedrijf BV")
        self.assertEqual(data["vat_id"], "NL987654321B01")
        self.assertEqual(data["kvk_number"], "87654321")

    def test_includes_recent_orders(self) -> None:
        """Creates 7 orders and checks that max 5 are returned."""
        for i in range(7):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                pickup_date=date.today(),
                pickup_location=self.location,
                status="processing",
                order_date=timezone.now() - timedelta(hours=i),
                total=Decimal("10.00"),
            )

        resp = self.client.get(self._url())
        data = resp.json()
        self.assertEqual(len(data["recent_orders"]), 5)
        self.assertEqual(data["order_count"], 7)

    def test_no_n_plus_1(self) -> None:
        """Query count stays constant regardless of how many orders exist."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        # Warm up middleware/session caches with a dummy request
        self.client.get(self._url())

        for i in range(5):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                pickup_date=date.today(),
                pickup_location=self.location,
                status="processing",
                order_date=timezone.now() - timedelta(hours=i),
                total=Decimal("5.00"),
            )

        with CaptureQueriesContext(connection) as ctx:
            self.client.get(self._url())
        count_with_5 = len(ctx)

        # Add 5 more orders
        for i in range(5):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                pickup_date=date.today(),
                pickup_location=self.location,
                status="processing",
                order_date=timezone.now() - timedelta(hours=10 + i),
                total=Decimal("5.00"),
            )
        with CaptureQueriesContext(connection) as ctx2:
            self.client.get(self._url())
        count_with_10 = len(ctx2)

        self.assertEqual(count_with_5, count_with_10)

    def test_404_for_nonexistent(self) -> None:
        """Returns 404 for a non-existent customer."""
        resp = self.client.get(self._url(customer_id=99999))
        self.assertEqual(resp.status_code, 404)


class TestCustomerEdit(TestCase):
    """Tests for the customer edit form view."""

    tenant: Tenant
    user: User
    customer: Customer
    wholesale: PriceCategory

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.user = User.objects.create_user(username="edituser", password="testpass")
        TenantStaff.objects.create(user=cls.user, tenant=cls.tenant, role=TenantStaff.ROLE_OWNER)
        cls.wholesale = PriceCategory.objects.create(
            name="Wholesale", slug="wholesale", tenant=cls.tenant
        )
        cls.customer = Customer.objects.create(
            tenant=cls.tenant,
            name="Edit Klant",
            email="edit@test.nl",
            phone="0611111111",
        )

    def setUp(self) -> None:
        self.client.login(username="edituser", password="testpass")

    def _url(self, customer_id: int | None = None) -> str:
        return reverse(
            "customers:customer_edit",
            args=[customer_id or self.customer.pk],
        )

    def test_edit_page_redirects_to_profile(self) -> None:
        """GET redirect naar het klantprofiel met de klantgegevens-card in edit-mode."""
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 302)
        self.assertIn(f"/customers/{self.customer.pk}/", resp["Location"])
        self.assertIn("edit=klantgegevens", resp["Location"])

    def test_update_name(self) -> None:
        """POST updates name and redirects."""
        resp = self.client.post(
            self._url(),
            {"name": "Nieuwe Naam", "same_as_billing": "on"},
        )
        self.assertEqual(resp.status_code, 302)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.name, "Nieuwe Naam")

    def test_update_creates_billing_address(self) -> None:
        """POST with address fields creates a billing Address."""
        self.client.post(
            self._url(),
            {
                "name": self.customer.name,
                "billing_company": "Test BV",
                "billing_address_1": "Straat 1",
                "billing_postcode": "1234AB",
                "billing_city": "Amsterdam",
                "same_as_billing": "on",
            },
        )
        addr = Address.objects.get(customer=self.customer, kind=Address.KIND_BILLING)
        self.assertEqual(addr.company, "Test BV")
        self.assertEqual(addr.city, "Amsterdam")

    def test_update_price_category(self) -> None:
        """POST sets price_category."""
        self.client.post(
            self._url(),
            {
                "name": self.customer.name,
                "price_category": str(self.wholesale.pk),
                "same_as_billing": "on",
            },
        )
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.price_category, self.wholesale)

    def test_clear_price_category_keeps_current(self) -> None:
        """POST with empty price_category keeps the current category."""
        self.customer.price_category = self.wholesale
        self.customer.save()

        self.client.post(
            self._url(),
            {
                "name": self.customer.name,
                "price_category": "",
                "same_as_billing": "on",
            },
        )
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.price_category, self.wholesale)

    def test_name_required(self) -> None:
        """POST with empty name redirects to the profile (error message), no change."""
        original_name = self.customer.name
        resp = self.client.post(self._url(), {"name": "", "same_as_billing": "on"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn(f"/customers/{self.customer.pk}/", resp["Location"])
        self.assertIn("edit=klantgegevens", resp["Location"])
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.name, original_name)

    def test_empty_address_deletes_existing(self) -> None:
        """POST without address fields deletes existing billing Address."""
        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_BILLING,
            address_1="Oude Straat 1",
            city="Utrecht",
        )
        self.client.post(
            self._url(),
            {"name": self.customer.name, "same_as_billing": "on"},
        )
        self.assertFalse(
            Address.objects.filter(customer=self.customer, kind=Address.KIND_BILLING).exists()
        )

    def test_same_as_billing_deletes_shipping(self) -> None:
        """POST with same_as_billing deletes existing shipping Address."""
        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_SHIPPING,
            address_1="Verzendstraat 1",
            city="Rotterdam",
        )
        self.client.post(
            self._url(),
            {
                "name": self.customer.name,
                "billing_address_1": "Factuurstraat 1",
                "billing_city": "Amsterdam",
                "same_as_billing": "on",
            },
        )
        self.assertTrue(
            Address.objects.filter(customer=self.customer, kind=Address.KIND_BILLING).exists()
        )
        self.assertFalse(
            Address.objects.filter(customer=self.customer, kind=Address.KIND_SHIPPING).exists()
        )

    def test_separate_shipping_address(self) -> None:
        """POST without same_as_billing creates separate shipping Address."""
        self.client.post(
            self._url(),
            {
                "name": self.customer.name,
                "billing_address_1": "Factuurstraat 1",
                "billing_city": "Amsterdam",
                "shipping_address_1": "Verzendstraat 2",
                "shipping_city": "Rotterdam",
            },
        )
        billing = Address.objects.get(customer=self.customer, kind=Address.KIND_BILLING)
        shipping = Address.objects.get(customer=self.customer, kind=Address.KIND_SHIPPING)
        self.assertEqual(billing.address_1, "Factuurstraat 1")
        self.assertEqual(shipping.address_1, "Verzendstraat 2")

    def test_update_company_fields(self) -> None:
        """POST saves company_name, vat_id, kvk_number to Customer."""
        self.client.post(
            self._url(),
            {
                "name": self.customer.name,
                "company_name": "Bakkerij BV",
                "vat_id": "NL123456789B01",
                "kvk_number": "12345678",
                "same_as_billing": "on",
            },
        )
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.company_name, "Bakkerij BV")
        self.assertEqual(self.customer.vat_id, "NL123456789B01")
        self.assertEqual(self.customer.kvk_number, "12345678")

    def test_update_without_company_fields(self) -> None:
        """POST without company fields leaves them empty."""
        self.client.post(
            self._url(),
            {"name": self.customer.name, "same_as_billing": "on"},
        )
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.company_name, "")
        self.assertEqual(self.customer.vat_id, "")
        self.assertEqual(self.customer.kvk_number, "")

    def test_404_for_nonexistent(self) -> None:
        """GET for non-existent customer returns 404."""
        resp = self.client.get(self._url(customer_id=99999))
        self.assertEqual(resp.status_code, 404)


class TestCategoryColumn(TestCase):
    """Tests for the price_category_name field and sorting in the list API."""

    tenant: Tenant
    user: User
    wholesale: PriceCategory

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.user = User.objects.create_user(username="catuser", password="testpass")
        TenantStaff.objects.create(user=cls.user, tenant=cls.tenant, role=TenantStaff.ROLE_OWNER)
        cls.wholesale = PriceCategory.objects.create(
            name="Wholesale", slug="wholesale", tenant=cls.tenant
        )

    def setUp(self) -> None:
        self.client.login(username="catuser", password="testpass")

    def _url(self) -> str:
        return reverse("customers:customer_list_api")

    def test_api_returns_price_category_name(self) -> None:
        """Lijst API bevat price_category_name."""
        Customer.objects.create(tenant=self.tenant, name="Retail klant")
        resp = self.client.get(self._url())
        data = resp.json()
        item = next(i for i in data["items"] if i["name"] == "Retail klant")
        self.assertEqual(item["price_category_name"], "Retail")

    def test_api_returns_business_category_name(self) -> None:
        """Business customer shows actual category name."""
        Customer.objects.create(tenant=self.tenant, name="Zakelijk", price_category=self.wholesale)
        resp = self.client.get(self._url())
        data = resp.json()
        item = next(i for i in data["items"] if i["name"] == "Zakelijk")
        self.assertEqual(item["price_category_name"], "Wholesale")

    def test_sort_by_price_category(self) -> None:
        """Sorting by price_category returns 200."""
        resp = self.client.get(self._url(), {"sort": "price_category", "order": "asc"})
        self.assertEqual(resp.status_code, 200)

    def test_categories_in_list_response(self) -> None:
        """List API response includes categories from database."""
        resp = self.client.get(self._url())
        data = resp.json()
        self.assertIn("categories", data)
        names = [c["name"] for c in data["categories"]]
        self.assertIn("Retail", names)
        self.assertIn("Wholesale", names)
        # All categories have real IDs (no null)
        self.assertTrue(all(c["id"] is not None for c in data["categories"]))


class TestSetCategory(TestCase):
    """Tests for the set-category API endpoint."""

    tenant: Tenant
    user: User
    wholesale: PriceCategory

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.user = User.objects.create_user(username="setcatuser", password="testpass")
        TenantStaff.objects.create(user=cls.user, tenant=cls.tenant, role=TenantStaff.ROLE_OWNER)
        cls.wholesale = PriceCategory.objects.create(
            name="Wholesale", slug="wholesale", tenant=cls.tenant
        )

    def setUp(self) -> None:
        self.client.login(username="setcatuser", password="testpass")

    def test_set_category(self) -> None:
        """Setting a valid category updates the customer."""
        customer = Customer.objects.create(tenant=self.tenant, name="Test")
        resp = self.client.post(
            reverse("customers:customer_set_category_api", args=[customer.pk]),
            data=json.dumps({"price_category_id": self.wholesale.pk}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        customer.refresh_from_db()
        self.assertEqual(customer.price_category, self.wholesale)

    def test_set_category_to_retail(self) -> None:
        """Setting category to retail PriceCategory updates the customer."""
        retail = PriceCategory.objects.get(slug="retail")
        customer = Customer.objects.create(
            tenant=self.tenant, name="Test", price_category=self.wholesale
        )
        resp = self.client.post(
            reverse("customers:customer_set_category_api", args=[customer.pk]),
            data=json.dumps({"price_category_id": retail.pk}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        customer.refresh_from_db()
        self.assertEqual(customer.price_category, retail)

    def test_null_category_returns_400(self) -> None:
        """Setting category to null returns 400."""
        customer = Customer.objects.create(tenant=self.tenant, name="Test")
        resp = self.client.post(
            reverse("customers:customer_set_category_api", args=[customer.pk]),
            data=json.dumps({"price_category_id": None}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_invalid_category_returns_404(self) -> None:
        """Non-existent category ID returns 404."""
        customer = Customer.objects.create(tenant=self.tenant, name="Test")
        resp = self.client.post(
            reverse("customers:customer_set_category_api", args=[customer.pk]),
            data=json.dumps({"price_category_id": 99999}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 404)

    def test_nonexistent_customer_returns_404(self) -> None:
        """Non-existent customer returns 404."""
        resp = self.client.post(
            reverse("customers:customer_set_category_api", args=[99999]),
            data=json.dumps({"price_category_id": self.wholesale.pk}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 404)


class TestAccountStatusListAPI(TestCase):
    """Tests for has_account and account_is_active in the list API."""

    tenant: Tenant
    user: User

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.user = User.objects.create_user(username="accstatuser", password="testpass")
        TenantStaff.objects.create(user=cls.user, tenant=cls.tenant, role=TenantStaff.ROLE_OWNER)

    def setUp(self) -> None:
        self.client.login(username="accstatuser", password="testpass")

    def _url(self) -> str:
        return reverse("customers:customer_list_api")

    def test_customer_without_account(self) -> None:
        """Customer without account: has_account=False, account_is_active=None."""
        customer = Customer.objects.create(tenant=self.tenant, name="Geen Account")
        resp = self.client.get(self._url())
        data = resp.json()
        item = next(i for i in data["items"] if i["id"] == customer.pk)
        self.assertFalse(item["has_account"])
        self.assertIsNone(item["account_is_active"])

    def test_customer_with_active_account(self) -> None:
        """Customer with active account: has_account=True, account_is_active=True."""
        from core.models import Tenant

        tenant = Tenant.objects.get(pk=1)
        customer = Customer.objects.create(tenant=tenant, name="Actief Account")
        acc_user = User.objects.create_user(username="acc_active", password="testpass")
        CustomerAccount.objects.create(
            user=acc_user, customer=customer, tenant=tenant, is_active=True
        )
        resp = self.client.get(self._url())
        data = resp.json()
        item = next(i for i in data["items"] if i["id"] == customer.pk)
        self.assertTrue(item["has_account"])
        self.assertTrue(item["account_is_active"])

    def test_customer_with_inactive_account(self) -> None:
        """Customer with inactive account: has_account=True, account_is_active=False."""
        from core.models import Tenant

        tenant = Tenant.objects.get(pk=1)
        customer = Customer.objects.create(tenant=tenant, name="Inactief Account")
        acc_user = User.objects.create_user(username="acc_inactive", password="testpass")
        CustomerAccount.objects.create(
            user=acc_user, customer=customer, tenant=tenant, is_active=False
        )
        resp = self.client.get(self._url())
        data = resp.json()
        item = next(i for i in data["items"] if i["id"] == customer.pk)
        self.assertTrue(item["has_account"])
        self.assertFalse(item["account_is_active"])


class TestAccountStatusDetailAPI(TestCase):
    """Tests for has_account and account_is_active in the detail (QuickView) API."""

    tenant: Tenant
    user: User
    customer: Customer

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.user = User.objects.create_user(username="accdetuser", password="testpass")
        TenantStaff.objects.create(user=cls.user, tenant=cls.tenant, role=TenantStaff.ROLE_OWNER)
        cls.customer = Customer.objects.create(
            tenant=cls.tenant, name="Detail Klant", email="detail@test.nl"
        )

    def setUp(self) -> None:
        self.client.login(username="accdetuser", password="testpass")

    def _url(self, customer_id: int | None = None) -> str:
        return reverse(
            "customers:customer_detail_api",
            args=[customer_id or self.customer.pk],
        )

    def test_detail_without_account(self) -> None:
        """QuickView for customer without account."""
        resp = self.client.get(self._url())
        data = resp.json()
        self.assertFalse(data["has_account"])
        self.assertIsNone(data["account_is_active"])

    def test_detail_with_active_account(self) -> None:
        """QuickView for customer with active account."""
        tenant = Tenant.objects.get(pk=1)
        acc_user = User.objects.create_user(username="det_active", password="testpass")
        CustomerAccount.objects.create(
            user=acc_user, customer=self.customer, tenant=tenant, is_active=True
        )
        resp = self.client.get(self._url())
        data = resp.json()
        self.assertTrue(data["has_account"])
        self.assertTrue(data["account_is_active"])

    def test_detail_with_inactive_account(self) -> None:
        """QuickView for customer with inactive account."""
        tenant = Tenant.objects.get(pk=1)
        acc_user = User.objects.create_user(username="det_inactive", password="testpass")
        CustomerAccount.objects.create(
            user=acc_user, customer=self.customer, tenant=tenant, is_active=False
        )
        resp = self.client.get(self._url())
        data = resp.json()
        self.assertTrue(data["has_account"])
        self.assertFalse(data["account_is_active"])


class TestCustomerCreate(TestCase):
    """Tests for the customer_create view."""

    tenant: Tenant
    retail: PriceCategory

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.retail = PriceCategory.objects.get(slug="retail")

    def setUp(self) -> None:
        super().setUp()
        self.user = User.objects.create_user(username="createuser", password="testpass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="createuser", password="testpass")

    def test_get_create_page(self) -> None:
        """GET /klanten/nieuw/ returns 200 with empty form."""
        resp = self.client.get(reverse("customers:create"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Nieuwe klant")

    def test_post_create_customer(self) -> None:
        """POST with name creates customer and redirects to profile edit-mode."""
        resp = self.client.post(reverse("customers:create"), {"name": "Nieuwe Bakker"})
        customer = Customer.objects.get(name="Nieuwe Bakker")
        expected = (
            reverse("customers:detail", args=[customer.pk]) + "?tab=overzicht&edit=klantgegevens"
        )
        self.assertRedirects(resp, expected)
        self.assertEqual(customer.tenant, self.tenant)

    def test_post_create_customer_saves_billing_company(self) -> None:
        """billing_company wordt opgeslagen op het factuuradres bij aanmaken."""
        resp = self.client.post(
            reverse("customers:create"),
            {
                "name": "Bakkerij Jansen",
                "same_as_billing": "on",
                "billing_company": "Jansen BV",
                "billing_address_1": "Dorpsstraat 1",
                "billing_postcode": "1234AB",
                "billing_city": "Dorp",
            },
        )
        self.assertEqual(resp.status_code, 302)
        customer = Customer.objects.get(name="Bakkerij Jansen")
        billing = customer.addresses.get(kind=Address.KIND_BILLING)
        self.assertEqual(billing.company, "Jansen BV")

    def test_post_create_without_name(self) -> None:
        """POST without name re-renders form with error."""
        resp = self.client.post(reverse("customers:create"), {"name": ""})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Naam is verplicht")

    def test_create_with_account_retail_gets_manual_frequency(self) -> None:
        """Creating customer+account with retail category sets invoice_frequency='manual'."""
        resp = self.client.post(
            reverse("customers:create"),
            {
                "name": "Retail Klant",
                "email": "retail@example.com",
                "create_account": "on",
                "price_category": str(self.retail.pk),
            },
        )
        self.assertEqual(resp.status_code, 302)
        customer = Customer.objects.get(name="Retail Klant")
        account = CustomerAccount.objects.get(customer=customer)
        self.assertEqual(account.invoice_frequency, "manual")

    def test_create_with_account_wholesale_gets_monthly_frequency(self) -> None:
        """Creating customer+account with wholesale category sets invoice_frequency='monthly'."""
        wholesale = PriceCategory.objects.create(
            tenant=self.tenant, name="Wholesale", slug="wholesale"
        )
        resp = self.client.post(
            reverse("customers:create"),
            {
                "name": "Wholesale Klant",
                "email": "wholesale@example.com",
                "create_account": "on",
                "price_category": str(wholesale.pk),
            },
        )
        self.assertEqual(resp.status_code, 302)
        customer = Customer.objects.get(name="Wholesale Klant")
        account = CustomerAccount.objects.get(customer=customer)
        self.assertEqual(account.invoice_frequency, "monthly")


class TestCustomerAccountCreate(TestCase):
    """Tests for customer_account_create and customer_account_toggle views."""

    tenant: Tenant
    retail: PriceCategory

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.retail = PriceCategory.objects.get(slug="retail")

    def setUp(self) -> None:
        super().setUp()
        self.user = User.objects.create_user(username="accuser", password="testpass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="accuser", password="testpass")
        self.customer = Customer.objects.create(
            name="Account Klant",
            email="klant@example.com",
            tenant=self.tenant,
        )

    def _create_url(self) -> str:
        return reverse("customers:customer_account_create", args=[self.customer.pk])

    def _toggle_url(self) -> str:
        return reverse("customers:customer_account_toggle", args=[self.customer.pk])

    def test_create_account_happy_path(self) -> None:
        """POST creates User + CustomerAccount and redirects."""
        resp = self.client.post(self._create_url())
        self.assertEqual(resp.status_code, 302)
        account = CustomerAccount.objects.get(customer=self.customer)
        self.assertTrue(account.is_active)
        self.assertEqual(account.user.email, "klant@example.com")
        self.assertFalse(account.user.has_usable_password())

    def test_create_account_with_on_account(self) -> None:
        """POST with allows_on_account sets the flag and payment term."""
        resp = self.client.post(
            self._create_url(),
            {"allows_on_account": "on", "payment_term_days": "14"},
        )
        self.assertEqual(resp.status_code, 302)
        account = CustomerAccount.objects.get(customer=self.customer)
        self.assertTrue(account.allows_on_account)
        self.assertEqual(account.payment_term_days, 14)

    def test_create_account_without_email(self) -> None:
        """POST for customer without email redirects with error."""
        self.customer.email = ""
        self.customer.save()
        resp = self.client.post(self._create_url())
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(CustomerAccount.objects.filter(customer=self.customer).exists())

    def test_create_account_duplicate(self) -> None:
        """POST when account already exists redirects with error."""
        # Create first account
        self.client.post(self._create_url())
        self.assertTrue(CustomerAccount.objects.filter(customer=self.customer).exists())
        # Try again
        resp = self.client.post(self._create_url())
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(CustomerAccount.objects.filter(customer=self.customer).count(), 1)

    def test_toggle_deactivate(self) -> None:
        """Toggle active account to inactive."""
        self.client.post(self._create_url())
        account = CustomerAccount.objects.get(customer=self.customer)
        self.assertTrue(account.is_active)
        resp = self.client.post(self._toggle_url())
        self.assertEqual(resp.status_code, 302)
        account.refresh_from_db()
        self.assertFalse(account.is_active)

    def test_toggle_activate(self) -> None:
        """Toggle inactive account to active."""
        self.client.post(self._create_url())
        account = CustomerAccount.objects.get(customer=self.customer)
        account.is_active = False
        account.save()
        resp = self.client.post(self._toggle_url())
        self.assertEqual(resp.status_code, 302)
        account.refresh_from_db()
        self.assertTrue(account.is_active)

    def test_create_retail_account_gets_manual_frequency(self) -> None:
        """Retail customer account should get invoice_frequency='manual'."""
        self.customer.price_category = self.retail
        self.customer.save()
        self.client.post(self._create_url())
        account = CustomerAccount.objects.get(customer=self.customer)
        self.assertEqual(account.invoice_frequency, "manual")

    def test_create_wholesale_account_gets_monthly_frequency(self) -> None:
        """Non-retail customer account should get invoice_frequency='monthly'."""
        wholesale = PriceCategory.objects.create(
            tenant=self.tenant, name="Wholesale", slug="wholesale"
        )
        self.customer.price_category = wholesale
        self.customer.save()
        self.client.post(self._create_url())
        account = CustomerAccount.objects.get(customer=self.customer)
        self.assertEqual(account.invoice_frequency, "monthly")


class TestCustomerAccountPasswordReset(TestCase):
    """Tests for customer_account_send_password_reset view."""

    tenant: Tenant
    retail: PriceCategory

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.retail = PriceCategory.objects.get(slug="retail")

    def setUp(self) -> None:
        super().setUp()
        self.staff = User.objects.create_user(username="resetstaff", password="testpass")
        TenantStaff.objects.create(user=self.staff, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="resetstaff", password="testpass")
        self.customer = Customer.objects.create(
            name="Reset Klant",
            email="reset@example.com",
            tenant=self.tenant,
            price_category=self.retail,
        )
        self.account_user = User.objects.create_user(
            username="reset@example.com", email="reset@example.com"
        )
        self.account = CustomerAccount.objects.create(
            user=self.account_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def _url(self) -> str:
        return reverse("customers:customer_account_password_reset", args=[self.customer.pk])

    def test_get_not_allowed(self) -> None:
        """GET returns 405."""
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 405)

    @patch("accounts.services.send_password_link", return_value=True)
    def test_sends_reset_email_for_active_account(self, mock_send: Any) -> None:
        """POST stuurt wachtwoord-reset mail en redirect met succes."""
        resp = self.client.post(self._url())
        self.assertEqual(resp.status_code, 302)
        mock_send.assert_called_once()
        account_arg = mock_send.call_args[0][0]
        self.assertEqual(account_arg.pk, self.account.pk)
        # Subject bevat bakkerij-naam
        subject_kwarg = mock_send.call_args[1]["subject"]
        self.assertIn("Wachtwoord opnieuw instellen", subject_kwarg)

    def test_fails_for_inactive_account(self) -> None:
        """POST voor inactief account redirect met error."""
        self.account.is_active = False
        self.account.save(update_fields=["is_active"])
        resp = self.client.post(self._url())
        self.assertEqual(resp.status_code, 302)

    def test_fails_for_nonexistent_account(self) -> None:
        """POST voor klant zonder account redirect met error."""
        self.account.delete()
        resp = self.client.post(self._url())
        self.assertEqual(resp.status_code, 302)

    def test_tenant_isolation(self) -> None:
        """POST voor klant van andere tenant geeft 404."""
        other_tenant = Tenant.objects.create(name="Andere Bakker", slug="andere")
        other_customer = Customer.objects.create(
            name="Andere Klant",
            email="ander@example.com",
            tenant=other_tenant,
            price_category=self.retail,
        )
        url = reverse("customers:customer_account_password_reset", args=[other_customer.pk])
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 404)

    def test_requires_login(self) -> None:
        """Niet-ingelogde user wordt geredirect naar login."""
        self.client.logout()
        resp = self.client.post(self._url())
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])
