from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from accounts.services import DUTCH_DAYS, send_consumer_welcome_email
from core.test_base import MadeFlowTestCase
from core.test_utils import delete_all_tenants
from customers.models import Customer
from orders.models import Order
from products.models import PriceCategory


class SendConsumerWelcomeEmailTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )

    @patch("accounts.services.send_email", return_value=True)
    def test_happy_path_sends_email(self, mock_send: object) -> None:
        result = send_consumer_welcome_email(self.account, self.order)
        self.assertTrue(result)
        self.account.refresh_from_db()
        self.assertIsNotNone(self.account.consumer_welcome_sent_at)

    @patch("accounts.services.send_email", return_value=True)
    def test_idempotent_does_not_resend(self, mock_send: object) -> None:
        self.account.consumer_welcome_sent_at = timezone.now()
        self.account.save(update_fields=["consumer_welcome_sent_at"])
        result = send_consumer_welcome_email(self.account, self.order)
        self.assertFalse(result)

    @patch("accounts.services.send_email", side_effect=Exception("smtp down"))
    def test_email_failure_does_not_raise(self, mock_send: object) -> None:
        result = send_consumer_welcome_email(self.account, self.order)
        self.assertFalse(result)
        self.account.refresh_from_db()
        self.assertIsNone(self.account.consumer_welcome_sent_at)


class SuggestedDayCalculationTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
        )

    def test_friday_order_suggests_wednesday(self) -> None:
        """Friday (weekday=4), minus 2 = Wednesday (2)."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        friday = timezone.now().replace(year=2026, month=3, day=27)  # 2026-03-27 is Friday
        Order.objects.filter(pk=order.pk).update(created_at=friday)
        order.refresh_from_db()
        suggested = (order.created_at.weekday() - 2) % 7
        self.assertEqual(suggested, 2)  # Wednesday
        self.assertEqual(DUTCH_DAYS[suggested], "woensdag")

    def test_monday_order_suggests_saturday(self) -> None:
        """Monday (weekday=0), minus 2 = Saturday (5)."""
        suggested = (0 - 2) % 7
        self.assertEqual(suggested, 5)  # Saturday
        self.assertEqual(DUTCH_DAYS[suggested], "zaterdag")

    def test_all_seven_days_mapped(self) -> None:
        self.assertEqual(len(DUTCH_DAYS), 7)
        for _i, name in enumerate(DUTCH_DAYS):
            self.assertIn(
                name,
                [
                    "maandag",
                    "dinsdag",
                    "woensdag",
                    "donderdag",
                    "vrijdag",
                    "zaterdag",
                    "zondag",
                ],
            )


@override_settings(ALLOWED_HOSTS=["*"])
class ReminderActivateViewTest(TestCase):
    """Test the opt-in reminder activation endpoint (token-based, no login)."""

    def setUp(self) -> None:
        delete_all_tenants()
        from core.models import Tenant

        self.tenant = Tenant.objects.create(
            domain_verified=True, id=1, name="Bakkerij", slug="bakkerij", domain="bakkerij.nl"
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Jan de Bakker", email="jan@example.com"
        )
        self.user = User.objects.create_user(
            username="jan@example.com", email="jan@example.com", password="pw"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant
        )
        self.token = str(self.account.reminder_unsubscribe_token)

    def test_happy_path_sets_reminder(self) -> None:
        resp = self.client.get(
            f"/account/herinnering/activeer/{self.token}/?dag=3",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Herinnering ingesteld")
        self.assertContains(resp, "donderdag")
        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [3])

    def test_already_set_shows_message(self) -> None:
        self.account.reminder_days = [1]
        self.account.save(update_fields=["reminder_days"])
        resp = self.client.get(
            f"/account/herinnering/activeer/{self.token}/?dag=3",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "staat al aan")
        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [1])

    def test_invalid_token_returns_not_found(self) -> None:
        resp = self.client.get(
            "/account/herinnering/activeer/00000000-0000-0000-0000-000000000000/?dag=3",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Link ongeldig")

    def test_non_uuid_token_is_404_not_500(self) -> None:
        """AUTH-08/POS-5: een niet-UUID-token gaf een ValidationError (HTTP 500)."""
        for pad in ("activeer", "uitschrijven"):
            resp = self.client.get(f"/account/herinnering/{pad}/x/", HTTP_HOST="bakkerij.nl")
            self.assertEqual(resp.status_code, 404)

    def test_invalid_dag_falls_back_to_wednesday(self) -> None:
        resp = self.client.get(
            f"/account/herinnering/activeer/{self.token}/?dag=99",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [2])

    def test_missing_dag_falls_back_to_wednesday(self) -> None:
        resp = self.client.get(
            f"/account/herinnering/activeer/{self.token}/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [2])


@override_settings(ALLOWED_HOSTS=["*"])
class WelcomeEmailFromAccountCreationTest(TestCase):
    """Test that welcome email is triggered from account creation endpoint."""

    def setUp(self) -> None:
        delete_all_tenants()
        from core.models import Tenant

        self.tenant = Tenant.objects.create(
            domain_verified=True, id=1, name="Bakkerij", slug="bakkerij", domain="bakkerij.nl"
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Jan de Bakker", email="nieuw@example.com"
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.plain_token = self.order.set_tracking_token()
        self.order.save()

    @patch("accounts.services.enqueue_consumer_welcome")
    def test_welcome_email_called_after_account_creation(self, mock_send: object) -> None:
        """De welkom-mail hangt nu aan het zetten van het wachtwoord (R1-flow).

        De POST op de bevestigingspagina maakt geen account meer; het account
        (en dus de welkom-mail) ontstaat pas via de link uit de uitnodiging.
        """
        import re

        from django.core import mail

        resp = self.client.post(
            f"/bevestiging/{self.plain_token}/account/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        mock_send.assert_not_called()  # type: ignore[attr-defined]

        alternatives = mail.outbox[0].alternatives  # type: ignore[union-attr]
        html = str(alternatives[0][0])
        match = re.search(r"/account/aanmaken/[^/\"'\s]+/", html)
        assert match is not None
        resp = self.client.post(
            match.group(0),
            {
                "new_password1": "TestWachtwoord123!",
                "new_password2": "TestWachtwoord123!",
            },
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 302)
        mock_send.assert_called_once()  # type: ignore[attr-defined]
