"""Tests for bestelherinnering cron + afmeld-endpoint (G10)."""

from __future__ import annotations

from datetime import date
from io import StringIO
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings

from accounts.models import CustomerAccount
from core.models import Tenant
from customers.models import Customer
from products.models import PriceCategory


class SendOrderRemindersAccountsCommandTest(TestCase):
    """Tests voor het send_order_reminders_accounts management command."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )

        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Vaste Klant", email="vast@test.nl", phone="0612345678"
        )
        self.user = User.objects.create_user(
            username="vast@test.nl", email="vast@test.nl", password="testpass123"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            reminder_days=[date.today().weekday()],
        )

    @patch("accounts.services.send_order_reminder", return_value=True)
    def test_sends_mail_on_matching_day(self, mock_send: Any) -> None:
        """Command stuurt mail aan accounts met reminder_days die vandaag bevatten."""
        call_command("send_order_reminders_accounts", stdout=StringIO())
        mock_send.assert_called_once_with(self.account)

    @patch("accounts.services.send_order_reminder", return_value=True)
    def test_skips_inactive_accounts(self, mock_send: Any) -> None:
        """Command slaat inactieve accounts over."""
        self.account.is_active = False
        self.account.save(update_fields=["is_active"])

        call_command("send_order_reminders_accounts", stdout=StringIO())
        mock_send.assert_not_called()

    @patch("accounts.services.send_order_reminder", return_value=True)
    def test_skips_accounts_without_reminder_days(self, mock_send: Any) -> None:
        """Command slaat accounts zonder reminder_days over."""
        self.account.reminder_days = []
        self.account.save(update_fields=["reminder_days"])

        call_command("send_order_reminders_accounts", stdout=StringIO())
        mock_send.assert_not_called()

    @patch("accounts.services.send_order_reminder", return_value=True)
    def test_skips_accounts_with_different_day(self, mock_send: Any) -> None:
        """Command slaat accounts over met reminder_days die vandaag niet bevatten."""
        other_day = (date.today().weekday() + 1) % 7
        self.account.reminder_days = [other_day]
        self.account.save(update_fields=["reminder_days"])

        call_command("send_order_reminders_accounts", stdout=StringIO())
        mock_send.assert_not_called()


@override_settings(ROOT_URLCONF="shop.urls")
class UnsubscribeEndpointTest(TestCase):
    """Tests voor het afmeld-endpoint."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )

        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Mail Klant", email="mail@test.nl", phone="0699999999"
        )
        self.user = User.objects.create_user(
            username="mail@test.nl", email="mail@test.nl", password="testpass123"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            reminder_days=[3],
        )

    def test_unsubscribe_clears_reminder_days(self) -> None:
        """Na bezoek afmeldlink: reminder_days = []."""
        token = str(self.account.reminder_unsubscribe_token)
        response = self.client.get(f"/account/herinnering/uitschrijven/{token}/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["success"])

        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [])

    def test_unsubscribe_rotates_token(self) -> None:
        """Token wordt geroteerd na gebruik."""
        old_token = self.account.reminder_unsubscribe_token
        self.client.get(f"/account/herinnering/uitschrijven/{old_token}/")

        self.account.refresh_from_db()
        self.assertNotEqual(self.account.reminder_unsubscribe_token, old_token)

    def test_old_token_invalid_after_rotation(self) -> None:
        """Oude token werkt niet meer na rotatie."""
        old_token = str(self.account.reminder_unsubscribe_token)
        self.client.get(f"/account/herinnering/uitschrijven/{old_token}/")

        # Tweede bezoek met oude token
        response = self.client.get(f"/account/herinnering/uitschrijven/{old_token}/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["success"])

    def test_unknown_token_shows_friendly_error(self) -> None:
        """Onbekend token geeft vriendelijke foutpagina."""
        fake_token = str(uuid4())
        response = self.client.get(f"/account/herinnering/uitschrijven/{fake_token}/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["success"])


class GetNextAvailableDateClosureTest(TestCase):
    """_get_next_available_date slaat een gesloten dag over (read-side via blocked_dates_for)."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

    def test_skips_blocked_day(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        from accounts.services import _get_next_available_date
        from announcements.models import Announcement

        before = _get_next_available_date(self.tenant)
        self.assertNotEqual(before, "")

        today = timezone.localdate()
        Announcement.objects.create(
            tenant=self.tenant,
            title="Dicht",
            body="Gesloten",
            start_date=today,
            end_date=today + timedelta(days=5),
            blocks_orders=True,
        )

        after = _get_next_available_date(self.tenant)

        # De gesloten dagen worden overgeslagen: nog steeds een datum, maar een latere.
        self.assertNotEqual(after, "")
        self.assertNotEqual(after, before)
