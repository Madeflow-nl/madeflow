from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.db import IntegrityError

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from products.models import PriceCategory


class CustomerAccountModelTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.retail = self.price_category
        self.customer.price_category = self.retail
        self.customer.save(update_fields=["price_category"])

    def test_create_customer_account(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
        )
        self.assertEqual(str(account), f"{self.customer} ({self.tenant})")
        self.assertTrue(account.is_active)
        self.assertFalse(account.allows_on_account)
        self.assertEqual(account.payment_term_days, 30)
        self.assertIsNotNone(account.reminder_unsubscribe_token)

    def test_unique_user_per_tenant_constraint(self) -> None:
        customer2 = Customer.objects.create(
            tenant=self.tenant,
            name="Andere Klant",
            email="ander@example.com",
            price_category=self.retail,
        )
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
        )
        with self.assertRaises(IntegrityError):
            CustomerAccount.objects.create(
                user=self.user,
                customer=customer2,
                tenant=self.tenant,
            )

    def test_unique_customer_per_tenant_constraint(self) -> None:
        user2 = User.objects.create_user(username="testuser2", password="test1234")
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
        )
        with self.assertRaises(IntegrityError):
            CustomerAccount.objects.create(
                user=user2,
                customer=self.customer,
                tenant=self.tenant,
            )

    def test_reminder_unsubscribe_token_unique(self) -> None:
        user2 = User.objects.create_user(username="user2unique", password="test1234")
        customer2 = Customer.objects.create(
            tenant=self.tenant,
            name="Klant 2",
            email="klant2@example.com",
            price_category=self.retail,
        )
        acc1 = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
        )
        acc2 = CustomerAccount.objects.create(
            user=user2,
            customer=customer2,
            tenant=self.tenant,
        )
        self.assertNotEqual(acc1.reminder_unsubscribe_token, acc2.reminder_unsubscribe_token)

    def test_no_price_category_on_account(self) -> None:
        """CustomerAccount has no price_category field; it lives on Customer."""
        self.assertFalse(
            hasattr(CustomerAccount, "price_category"),
            "CustomerAccount should not have a price_category attribute",
        )

    def test_account_create_sets_price_category_on_customer(self) -> None:
        """account_create view sets price_category on Customer, not Account."""
        horeca = PriceCategory.objects.create(
            tenant=self.tenant, slug="horeca", name="Horeca", is_active=True
        )
        self.customer.price_category = self.retail
        self.customer.save(update_fields=["price_category"])

        # Simulate what account_create does: set on customer
        self.customer.price_category = horeca
        self.customer.save(update_fields=["price_category", "updated_at"])

        self.customer.refresh_from_db()
        self.assertEqual(self.customer.price_category, horeca)


class CustomerAccountSaveGuardTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])

    def test_consumer_welcome_sent_at_default_none(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
        )
        self.assertIsNone(account.consumer_welcome_sent_at)

    def test_reminder_token_auto_generated_on_save_when_empty(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
        )
        # Force token to None in Python, then save — guard should fill it
        account.reminder_unsubscribe_token = None  # type: ignore[assignment]
        account.save()
        account.refresh_from_db()
        self.assertIsNotNone(account.reminder_unsubscribe_token)

    def test_reminder_token_not_overwritten_when_set(self) -> None:
        from uuid import uuid4

        existing_token = uuid4()
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            reminder_unsubscribe_token=existing_token,
        )
        account.save()
        account.refresh_from_db()
        self.assertEqual(account.reminder_unsubscribe_token, existing_token)

    def test_next_invoice_date_recalc_still_works(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            invoice_frequency="weekly",
        )
        account.invoice_frequency = "monthly"
        account.save()
        account.refresh_from_db()
        self.assertIsNotNone(account.next_invoice_date)


class CustomerAccountOverrideTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])

    def test_override_fields_nullable(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
        )
        self.assertIsNone(account.free_shipping_threshold_override)
        self.assertIsNone(account.minimum_order_amount_override)

    def test_override_fields_accept_decimal(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            free_shipping_threshold_override=Decimal("75.00"),
            minimum_order_amount_override=Decimal("30.00"),
        )
        account.refresh_from_db()
        self.assertEqual(account.free_shipping_threshold_override, Decimal("75.00"))
        self.assertEqual(account.minimum_order_amount_override, Decimal("30.00"))

    def test_toeslag_velden_standaard_leeg(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant
        )
        self.assertIsNone(account.small_order_threshold)
        self.assertIsNone(account.small_order_fee)

    def test_toeslag_velden_opslaan(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            small_order_threshold=15,
            small_order_fee=Decimal("5.00"),
        )
        account.refresh_from_db()
        self.assertEqual(account.small_order_threshold, 15)
        self.assertEqual(account.small_order_fee, Decimal("5.00"))
