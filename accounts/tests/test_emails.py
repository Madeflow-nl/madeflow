from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from accounts.models import CustomerAccount
from accounts.services import (
    send_account_welcome_email,
    send_order_confirmation_on_account,
    send_order_reminder,
    send_payment_received_on_account,
)
from core.models import Tenant
from customers.models import Customer
from notifications.context import (
    build_account_welcome_context,
    build_order_on_account_context,
    build_order_reminder_context,
    build_payment_received_context,
)
from orders.models import Order, OrderLine, PickupLocation
from products.models import PriceCategory, Product


class _EmailTestMixin:
    """Shared setUp for all email tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.domain_verified = True
        self.tenant.save(update_fields=["domain_verified"])
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.user = User.objects.create_user(
            username="email@test.com", email="email@test.com", password="testpass123"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Email Klant",
            email="email@test.com",
            price_category=self.retail,
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )


class AccountWelcomeEmailTest(_EmailTestMixin, TestCase):
    @patch("notifications.services.EmailMultiAlternatives")
    def test_welcome_email_sent(self, mock_email_cls: Any) -> None:
        """Welkomstmail wordt verstuurd."""
        mock_email_cls.return_value.send.return_value = 1
        result = send_account_welcome_email(self.account)
        self.assertTrue(result)
        mock_email_cls.assert_called_once()

    @patch("notifications.services.EmailMultiAlternatives")
    def test_welcome_email_with_explicit_url(self, mock_email_cls: Any) -> None:
        """Welkomstmail accepteert expliciete password URL."""
        mock_email_cls.return_value.send.return_value = 1
        result = send_account_welcome_email(
            self.account, password_set_url="https://example.com/set-pw/"
        )
        self.assertTrue(result)
        call_args = mock_email_cls.return_value.attach_alternative.call_args
        html_body = call_args[0][0]
        self.assertIn("https://example.com/set-pw/", html_body)

    @patch("notifications.services.EmailMultiAlternatives")
    def test_welcome_email_generates_url_if_not_provided(self, mock_email_cls: Any) -> None:
        """Welkomstmail genereert URL als deze niet is meegegeven."""
        mock_email_cls.return_value.send.return_value = 1
        result = send_account_welcome_email(self.account)
        self.assertTrue(result)
        call_args = mock_email_cls.return_value.attach_alternative.call_args
        html_body = call_args[0][0]
        self.assertIn("/account/wachtwoord-instellen/", html_body)

    def test_welcome_context_has_required_keys(self) -> None:
        """Context builder bevat alle vereiste variabelen."""
        context = build_account_welcome_context(self.account, "https://example.com/set-pw/")
        self.assertEqual(context["customer_name"], "Email Klant")
        self.assertEqual(context["password_set_url"], "https://example.com/set-pw/")
        self.assertIn("token_expiry_hours", context)
        self.assertIn("bakkerij_naam", context)
        # K5 tokens aanwezig
        self.assertIn("accent", context)
        self.assertIn("button", context)
        self.assertIn("font_body", context)

    def test_welcome_email_no_email_returns_false(self) -> None:
        """Geen e-mailadres geeft False terug."""
        self.user.email = ""
        self.user.save(update_fields=["email"])
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        result = send_account_welcome_email(self.account)
        self.assertFalse(result)


class _OrderEmailTestMixin(_EmailTestMixin):
    """Shared setUp that also creates an order."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Test Locatie")
        self.product = Product.objects.create(tenant=self.tenant, name="Brood", sku="BRD-001")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_date=timezone.now().date() + timedelta(days=2),
            pickup_location=self.location,
            payment_term_days=30,
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
        )


class OrderOnAccountEmailTest(_OrderEmailTestMixin, TestCase):
    @patch("notifications.services.EmailMultiAlternatives")
    def test_order_on_account_email_sent(self, mock_email_cls: Any) -> None:
        """Bestelbevestiging op rekening wordt verstuurd."""
        mock_email_cls.return_value.send.return_value = 1
        result = send_order_confirmation_on_account(self.order)
        self.assertTrue(result)
        mock_email_cls.assert_called_once()

    def test_order_on_account_context_has_payment_info(self) -> None:
        """Context bevat betaaltermijn en vervaldatum."""
        context = build_order_on_account_context(self.order)
        self.assertEqual(context["payment_term_days"], 30)
        self.assertNotEqual(context["payment_due_date"], "")
        self.assertIn("payment_display", context)
        self.assertEqual(context["payment_display"]["value"], "Op rekening")

    def test_order_on_account_due_date_correct(self) -> None:
        """Vervaldatum is correct berekend (order_date + payment_term_days)."""
        context = build_order_on_account_context(self.order)
        expected_date = self.order.payment_due_date
        self.assertIsNotNone(expected_date)
        # Format dd-mm-yyyy
        expected_str = expected_date.strftime("%d-%m-%Y")  # type: ignore[union-attr]
        self.assertEqual(context["payment_due_date"], expected_str)

    def test_order_on_account_context_has_k5_tokens(self) -> None:
        """Context bevat K5 BrandKit tokens."""
        context = build_order_on_account_context(self.order)
        self.assertIn("accent", context)
        self.assertIn("success", context)
        self.assertIn("success_tint", context)

    @patch("notifications.services.EmailMultiAlternatives")
    def test_order_on_account_no_email_returns_false(self, mock_email_cls: Any) -> None:
        """Geen klant-e-mail geeft False terug."""
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        result = send_order_confirmation_on_account(self.order)
        self.assertFalse(result)
        mock_email_cls.assert_not_called()


class PaymentReceivedEmailTest(_OrderEmailTestMixin, TestCase):
    @patch("notifications.services.EmailMultiAlternatives")
    def test_payment_received_email_sent(self, mock_email_cls: Any) -> None:
        """Betaalbevestiging wordt verstuurd."""
        mock_email_cls.return_value.send.return_value = 1
        result = send_payment_received_on_account(self.order)
        self.assertTrue(result)
        mock_email_cls.assert_called_once()

    def test_payment_received_context_has_required_keys(self) -> None:
        """Context bevat bestelnummer, bedrag en betaaldatum."""
        context = build_payment_received_context(self.order)
        self.assertEqual(context["customer_name"], "Email Klant")
        self.assertEqual(context["order_number"], self.order.order_number)
        self.assertIn("amount", context)
        self.assertIn("payment_date", context)
        self.assertNotEqual(context["payment_date"], "")

    @patch("notifications.services.EmailMultiAlternatives")
    def test_payment_received_html_contains_banner(self, mock_email_cls: Any) -> None:
        """Betaalbevestiging HTML bevat groene status banner."""
        mock_email_cls.return_value.send.return_value = 1
        send_payment_received_on_account(self.order)
        call_args = mock_email_cls.return_value.attach_alternative.call_args
        html_body = call_args[0][0]
        self.assertIn("Betaling ontvangen", html_body)


class OrderReminderEmailTest(_EmailTestMixin, TestCase):
    @patch("notifications.services.EmailMultiAlternatives")
    def test_reminder_email_sent(self, mock_email_cls: Any) -> None:
        """Bestelherinnering wordt verstuurd."""
        mock_email_cls.return_value.send.return_value = 1
        result = send_order_reminder(self.account)
        self.assertTrue(result)
        mock_email_cls.assert_called_once()

    def test_reminder_context_has_afmeld_url(self) -> None:
        """Context bevat de afmeldlink op het NIEUWE Customer-token (COMMIT_5)."""
        self.tenant.domain = "test.example.com"
        self.tenant.save(update_fields=["domain"])
        context = build_order_reminder_context(self.account)
        self.assertIn("afmeld_url", context)
        self.assertIn(str(self.account.customer.email_pref_token), context["afmeld_url"])
        self.assertTrue(context["afmeld_url"].endswith("/bestelherinnering/"))
        # oude veld vervallen ten gunste van het footer-token
        self.assertNotIn("unsubscribe_url", context)

    def test_reminder_context_has_shop_url(self) -> None:
        """Context bevat shop URL."""
        self.tenant.domain = "test.example.com"
        self.tenant.save(update_fields=["domain"])
        context = build_order_reminder_context(self.account)
        self.assertEqual(context["shop_url"], "https://test.example.com")

    def test_reminder_context_has_k5_tokens(self) -> None:
        """Context bevat K5 BrandKit tokens."""
        context = build_order_reminder_context(self.account)
        self.assertIn("accent", context)
        self.assertIn("button", context)
        self.assertIn("font_body", context)
        self.assertIn("bakkerij_naam", context)

    @patch("notifications.services.EmailMultiAlternatives")
    def test_reminder_html_contains_afmeld_link(self, mock_email_cls: Any) -> None:
        """Herinnerings-HTML bevat de afmeld-knop (footer-partial, nieuw token)."""
        self.tenant.domain = "test.example.com"
        self.tenant.save(update_fields=["domain"])
        mock_email_cls.return_value.send.return_value = 1
        send_order_reminder(self.account)
        call_args = mock_email_cls.return_value.attach_alternative.call_args
        html_body = call_args[0][0]
        self.assertIn("/account/mail/afmelden/", html_body)
        self.assertIn("Afmelden", html_body)

    def test_reminder_no_email_returns_false(self) -> None:
        """Geen e-mailadres geeft False terug."""
        self.user.email = ""
        self.user.save(update_fields=["email"])
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        result = send_order_reminder(self.account)
        self.assertFalse(result)
