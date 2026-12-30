"""Tests for customer account frequency update and default on create."""

from __future__ import annotations

from django.urls import reverse

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase


class CustomerAccountFrequencyTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            invoice_frequency="monthly",
        )
        self.client.force_login(self.user)
        # Sinds COMMIT_5 loopt invoice_frequency via de OVERRIDABLE_FIELDS-
        # registry. URL = update_account_setting met field_name=invoice_frequency.
        self.url = reverse(
            "customers:update_account_setting",
            kwargs={"customer_id": self.customer.pk, "field_name": "invoice_frequency"},
        )

    def test_update_frequency_to_weekly(self) -> None:
        response = self.client.post(self.url, {"value": "weekly"})
        self.assertEqual(response.status_code, 302)
        self.account.refresh_from_db()
        self.assertEqual(self.account.invoice_frequency, "weekly")
        self.assertIsNotNone(self.account.next_invoice_date)

    def test_update_frequency_to_manual(self) -> None:
        self.client.post(self.url, {"value": "manual"})
        self.account.refresh_from_db()
        self.assertEqual(self.account.invoice_frequency, "manual")
        self.assertIsNone(self.account.next_invoice_date)

    def test_invalid_frequency_rejected(self) -> None:
        self.client.post(self.url, {"value": "daily"})
        self.account.refresh_from_db()
        self.assertEqual(self.account.invoice_frequency, "monthly")

    def test_frequency_shown_on_detail_page(self) -> None:
        detail_url = reverse(
            "customers:detail",
            kwargs={"customer_id": self.customer.pk},
        )
        response = self.client.get(detail_url)
        # Frequentie is opgegaan in de Facturatie-chip + de 3-standen-modal
        # (de aparte frequentie-rij bestaat niet meer).
        self.assertContains(response, "maandelijks")  # chip toont de frequentie
        self.assertContains(response, "Frequentie")  # modal-veldlabel


class CustomerAccountCreateDefaultFrequencyTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse(
            "customers:customer_account_create",
            kwargs={"customer_id": self.customer.pk},
        )

    def test_account_create_sets_manual_for_retail(self) -> None:
        response = self.client.post(
            self.url, {"allows_on_account": "on", "payment_term_days": "30"}
        )
        self.assertEqual(response.status_code, 302)
        account = CustomerAccount.objects.get(customer=self.customer, tenant=self.tenant)
        self.assertEqual(account.invoice_frequency, "manual")
