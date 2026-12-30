"""Tests for bulk invoice generation endpoint."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomerAccount
from alerts.models import Alert
from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import Product


class InvoiceGenerateAllTest(MadeFlowTestCase):
    """Tests for invoice_generate_all endpoint."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()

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

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )

        self.customer2 = Customer.objects.create(
            tenant=self.tenant,
            name="Klant Twee",
            email="twee@example.com",
        )

        # Create accounts
        from django.contrib.auth.models import User

        self.user2 = User.objects.create_user(username="user2", password="testpass")
        self.account1 = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
            invoice_frequency="monthly",
        )
        self.client.force_login(self.user)
        self.account2 = CustomerAccount.objects.create(
            user=self.user2,
            customer=self.customer2,
            tenant=self.tenant,
            allows_on_account=True,
            invoice_frequency="weekly",
        )

        self.url = reverse("orders:invoice_generate_all")

    def tearDown(self) -> None:
        cache.clear()

    def _create_order(self, customer: Customer | None = None, **kwargs: Any) -> Order:
        """Create an order with a line item."""
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": customer or self.customer,
            "status": "completed",
            "payment_method": "on_account",
            "order_date": timezone.now(),
            "pickup_date": date(2026, 3, 10),
            "total": Decimal("50.00"),
            "billing_name": (customer or self.customer).name,
            "billing_email": (customer or self.customer).email,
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

    def test_bulk_happy_path(self) -> None:
        """Bulk generates invoices for multiple customers."""
        self._create_order(customer=self.customer)
        self._create_order(customer=self.customer2)

        response = self.client.post(self.url)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["created"], 2)
        self.assertEqual(len(data["invoices"]), 2)

    def test_bulk_empty_state(self) -> None:
        """Bulk returns zero created when no outstanding orders."""
        response = self.client.post(self.url)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["created"], 0)
        self.assertEqual(data["invoices"], [])

    def test_bulk_creates_alert(self) -> None:
        """Bulk creates an alert for the bell icon."""
        self._create_order(customer=self.customer)

        self.client.post(self.url)

        alerts = Alert.objects.filter(tenant=self.tenant, alert_type="invoice_drafts")
        self.assertEqual(alerts.count(), 1)
        alert = alerts.first()
        assert alert is not None
        self.assertIn("1 factuur", alert.title)

    def test_bulk_updates_account_scheduling(self) -> None:
        """Bulk updates last_invoiced_at on customer accounts."""
        self._create_order(customer=self.customer)

        self.client.post(self.url)

        self.account1.refresh_from_db()
        self.assertIsNotNone(self.account1.last_invoiced_at)

    def test_bulk_requires_post(self) -> None:
        """GET to bulk endpoint returns 405."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 405)

    def test_bulk_creates_drafts_not_sent(self) -> None:
        """Bulk always creates draft invoices, even if auto_send is on."""
        self.tenant.auto_send_invoices = True
        self.tenant.save()
        self._create_order(customer=self.customer)

        data = self.client.post(self.url).json()

        from orders.models import Invoice

        invoice = Invoice.objects.get(pk=data["invoices"][0]["invoice_id"])
        self.assertIsNone(invoice.sent_at)

    def test_parity_billable_paneel_knop(self) -> None:
        """Paneel, knop en billable() zien per definitie dezelfde orders (pinned)."""
        afhaal_oud = self._create_order(customer=self.customer, pickup_date=date(2020, 1, 1))
        bezorg = self._create_order(
            customer=self.customer2, pickup_date=None, delivery_date=date(2026, 2, 1)
        )
        afhaal = self._create_order(customer=self.customer, pickup_date=date(2026, 3, 10))
        # Niet-billable controle: split-parent (completed + on_account + geen factuur,
        # maar uitgesloten door billable()) mag in geen enkel pad opduiken.
        self._create_order(customer=self.customer2, is_split_parent=True)

        expected = {afhaal_oud.id, bezorg.id, afhaal.id}

        billable_ids = set(Order.objects.billable(self.tenant).values_list("id", flat=True))

        paneel = self.client.get(reverse("orders:invoice_pending_api")).json()
        paneel_ids = {o["id"] for item in paneel["items"] for o in item["orders"]}

        # De knop factureert; daarna hebben precies die orders een factuur.
        self.client.post(self.url)
        knop_ids = set(
            Order.objects.filter(tenant=self.tenant, invoice__isnull=False).values_list(
                "id", flat=True
            )
        )

        self.assertEqual(billable_ids, expected)
        self.assertEqual(paneel_ids, expected)
        self.assertEqual(knop_ids, expected)

    def test_bulk_includes_delivery_order(self) -> None:
        """Bezorg-order (pickup_date=None) wordt door de knop meegenomen."""
        self._create_order(customer=self.customer, pickup_date=None, delivery_date=date(2026, 2, 1))

        data = self.client.post(self.url).json()

        self.assertEqual(data["created"], 1)

    def test_delete_draft_returns_orders_to_billable(self) -> None:
        """Tripwire: een verwijderd concept geeft zijn orders terug aan billable()."""
        order = self._create_order(customer=self.customer)
        self.assertIn(order, Order.objects.billable(self.tenant))

        data = self.client.post(self.url).json()
        order.refresh_from_db()
        self.assertIsNotNone(order.invoice)
        self.assertNotIn(order, Order.objects.billable(self.tenant))

        invoice_id = data["invoices"][0]["invoice_id"]
        del_url = reverse("orders:invoice_delete_draft", args=[invoice_id])
        response = self.client.post(del_url)

        self.assertEqual(response.status_code, 200)
        order.refresh_from_db()
        self.assertIsNone(order.invoice)
        self.assertIn(order, Order.objects.billable(self.tenant))
