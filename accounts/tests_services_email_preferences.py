"""Service-tests voor accounts.services.email_preferences.unsubscribe (ADR-0002 laag 2)."""

from __future__ import annotations

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from accounts.services.email_preferences import (
    UnsubscribeNotPossible,
    set_customer_mail_toggles,
    unsubscribe,
    update_email_preferences,
)
from core.test_base import MadeFlowTestCase


class UnsubscribeServiceTests(MadeFlowTestCase):
    def test_bak_disables_baking_reminder(self) -> None:
        unsubscribe(self.customer, "bak")
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.baking_reminder_enabled)

    def test_review_disables_review_request(self) -> None:
        unsubscribe(self.customer, "review")
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.review_request_enabled)

    def test_maandbericht_disables_monthly_update(self) -> None:
        """Zonder deze tak zou de afmeldknop onderaan het maandbericht niets doen."""
        unsubscribe(self.customer, "maandbericht")
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.monthly_update_enabled)

    def test_bestelherinnering_clears_reminder_days(self) -> None:
        user = User.objects.create_user(username="svc-bh@test.nl", password="x")
        account = CustomerAccount.objects.create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            reminder_days=[1, 3],
        )
        unsubscribe(self.customer, "bestelherinnering")
        account.refresh_from_db()
        self.assertEqual(account.reminder_days, [])

    def test_bestelherinnering_without_account_raises(self) -> None:
        with self.assertRaises(UnsubscribeNotPossible):
            unsubscribe(self.customer, "bestelherinnering")

    def test_unknown_soort_raises_valueerror_without_save(self) -> None:
        with self.assertRaises(ValueError):
            unsubscribe(self.customer, "onbekend")
        self.customer.refresh_from_db()
        # fail-closed: geen enkele toggle aangeraakt
        self.assertTrue(self.customer.baking_reminder_enabled)
        self.assertTrue(self.customer.review_request_enabled)


class UpdateEmailPreferencesServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        user = User.objects.create_user(username="prefs@test.nl", password="x")
        self.account = CustomerAccount.objects.create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            reminder_days=[2],
        )

    def test_schrijft_alle_drie_voorkeuren(self) -> None:
        update_email_preferences(
            self.account,
            reminder_days=[0, 4],
            baking_reminder_enabled=False,
            review_request_enabled=False,
        )
        self.account.refresh_from_db()
        self.customer.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [0, 4])
        self.assertFalse(self.customer.baking_reminder_enabled)
        self.assertFalse(self.customer.review_request_enabled)

    def test_lege_dagen_zet_bestelherinnering_uit(self) -> None:
        update_email_preferences(
            self.account,
            reminder_days=[],
            baking_reminder_enabled=True,
            review_request_enabled=True,
        )
        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [])

    def test_ongeldige_dag_faalt_closed_zonder_save(self) -> None:
        with self.assertRaises(ValueError):
            update_email_preferences(
                self.account,
                reminder_days=[9],
                baking_reminder_enabled=False,
                review_request_enabled=False,
            )
        self.account.refresh_from_db()
        self.customer.refresh_from_db()
        # niets opgeslagen
        self.assertEqual(self.account.reminder_days, [2])
        self.assertTrue(self.customer.baking_reminder_enabled)

    def test_token_roteert_niet_bij_voorkeuren_update(self) -> None:
        """Tripwire: save(update_fields zonder email) roteert het token niet."""
        old_token = self.customer.email_pref_token
        update_email_preferences(
            self.account,
            reminder_days=[1],
            baking_reminder_enabled=False,
            review_request_enabled=False,
        )
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.email_pref_token, old_token)


class SetCustomerMailTogglesServiceTests(MadeFlowTestCase):
    def test_zet_beide_toggles_zonder_account(self) -> None:
        # self.customer heeft geen account; toggles leven op Customer
        set_customer_mail_toggles(
            self.customer, baking_reminder_enabled=False, review_request_enabled=False
        )
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.baking_reminder_enabled)
        self.assertFalse(self.customer.review_request_enabled)

    def test_roteert_token_niet(self) -> None:
        old_token = self.customer.email_pref_token
        set_customer_mail_toggles(
            self.customer, baking_reminder_enabled=False, review_request_enabled=True
        )
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.email_pref_token, old_token)
