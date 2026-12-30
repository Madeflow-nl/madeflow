from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth.models import AnonymousUser, User
from django.test import RequestFactory, TestCase
from django.utils import timezone

from accounts.models import CustomerAccount
from accounts.utils import detect_reminder_pattern, get_customer_account
from core.models import Tenant
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import PriceCategory, Product, ProductPrice, VatCategory


class GetCustomerAccountTest(TestCase):
    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )

    def test_anonymous_user_returns_none(self) -> None:
        request = self.factory.get("/")
        request.user = AnonymousUser()
        self.assertIsNone(get_customer_account(request))

    def test_authenticated_user_without_account_returns_none(self) -> None:
        user = User.objects.create_user(username="noaccount", password="test1234")
        request = self.factory.get("/")
        request.user = user
        self.assertIsNone(get_customer_account(request))

    def test_authenticated_user_with_account(self) -> None:
        user = User.objects.create_user(username="withaccount", password="test1234")
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="Met Account",
            email="met@example.com",
            price_category=self.retail,
        )
        account = CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
        )
        request = self.factory.get("/")
        request.user = user
        request.tenant = self.tenant  # type: ignore[attr-defined]
        result = get_customer_account(request)
        self.assertEqual(result, account)


class DetectReminderPatternTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.vat, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.09")}
        )
        self.user = User.objects.create_user(username="patternuser", password="test1234")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Pattern Klant",
            email="pattern@example.com",
            price_category=self.retail,
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Test Brood",
            sku="TEST-001",
            vat_category=self.vat,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("3.50")
        )
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Test Locatie")

    def _create_order(self, order_date: date) -> Order:
        """Helper to create an order and set created_at to a specific date."""
        aware_dt = timezone.make_aware(datetime.combine(order_date, time(12, 0)))
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="cod",
            order_date=aware_dt,
            total=Decimal("3.50"),
            pickup_date=order_date,
            pickup_location=self.location,
        )
        # Override auto_now_add created_at via update() so weekday matches order_date
        Order.objects.filter(pk=order.pk).update(created_at=aware_dt)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.21"),
            total_price=Decimal("3.21"),
        )
        return order

    def test_zero_orders_returns_none(self) -> None:
        self.assertIsNone(detect_reminder_pattern(self.account))

    def test_one_order_returns_none(self) -> None:
        self._create_order(date.today())
        self.assertIsNone(detect_reminder_pattern(self.account))

    def test_two_orders_same_weekday_returns_day(self) -> None:
        # Find two dates on the same weekday (Monday = 0)
        today = date.today()
        days_since_mon = (today.weekday() - 0) % 7
        monday1 = today - timedelta(days=days_since_mon if days_since_mon > 0 else 7)
        monday2 = monday1 - timedelta(days=7)

        self._create_order(monday1)
        self._create_order(monday2)

        result = detect_reminder_pattern(self.account)
        self.assertEqual(result, 0)  # Monday = 0

    def test_two_orders_different_weekdays_returns_none(self) -> None:
        today = date.today()
        days_since_mon = (today.weekday() - 0) % 7
        monday = today - timedelta(days=days_since_mon if days_since_mon > 0 else 7)
        tuesday = monday + timedelta(days=1)

        self._create_order(monday)
        self._create_order(tuesday)

        result = detect_reminder_pattern(self.account)
        self.assertIsNone(result)


class PaymentDueDateTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Due Date Klant",
            email="due@example.com",
            price_category=self.retail,
        )
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Due Date Locatie")

    def test_payment_due_date_with_term(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("100.00"),
            pickup_location=self.location,
            payment_term_days=30,
        )
        expected = order.created_at.date() + timedelta(days=30)
        self.assertEqual(order.payment_due_date, expected)

    def test_payment_due_date_without_term(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("50.00"),
            pickup_location=self.location,
        )
        self.assertIsNone(order.payment_due_date)
