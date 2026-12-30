"""Tests for the facturatie settings tab."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomerAccount
from core.forms import FacturatieForm
from core.models.activity import ActivityLog
from core.test_base import MadeFlowTestCase
from customers.models import Customer


class SettingsFacturatieTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        self.url = reverse("core:settings_tab", kwargs={"tab": "facturatie"})

    def test_get_shows_auto_send_toggle(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "auto_send_invoices")
        self.assertContains(response, "invoice_day_of_week")

    def test_accounting_cards_no_longer_on_facturatie(self) -> None:
        """Regressie COMMIT_2: de boekhoud-kaarten verhuisden naar Boekhouding."""
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        response = self.client.get(self.url)
        self.assertNotContains(response, "Boekhoudpakket")
        self.assertNotContains(response, "Boekhoudexport")
        self.assertNotContains(response, "Boekhoudkoppeling")
        self.assertNotContains(response, "accounting_export_format")

    def test_facturatie_tab_has_no_separate_accounting_form(self) -> None:
        """Regressie invoice_prefix-bug (COMMIT_2): vóór de verhuizing had de
        Facturatie-tab een tweede, losse <form> (Boekhoudpakket) die alleen
        accounting_export_format postte; submitten daarvan liet FacturatieForm
        de invoice_prefix leeg posten en dus wissen. Die losse form is nu weg,
        zodat de tab vanuit de UI alleen nog via één volledige form post."""
        response = self.client.get(self.url)
        self.assertNotContains(response, 'name="accounting_export_format"')

    def test_full_form_save_preserves_invoice_prefix(self) -> None:
        """De volledige Facturatie-form (de enige nu) bewaart de prefix."""
        self.client.post(
            self.url,
            {
                "invoice_day_of_week": "0",
                "invoice_prefix": "KEK",
                "bank_account_name": "",
                "invoice_payment_terms_days": "14",
            },
        )
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.invoice_prefix, "KEK")

    def test_save_auto_send_on(self) -> None:
        self.client.post(
            self.url,
            {
                "auto_send_invoices": "on",
                "invoice_day_of_week": "0",
                "invoice_prefix": "MF",
                "bank_account_name": "",
                "invoice_payment_terms_days": "14",
            },
        )
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.auto_send_invoices)

    def test_save_auto_send_off(self) -> None:
        self.tenant.auto_send_invoices = True
        self.tenant.save(update_fields=["auto_send_invoices"])
        self.client.post(
            self.url,
            {
                "invoice_day_of_week": "0",
                "invoice_prefix": "MF",
                "bank_account_name": "",
                "invoice_payment_terms_days": "14",
            },
        )
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.auto_send_invoices)

    def test_save_invoice_day_of_week(self) -> None:
        self.client.post(
            self.url,
            {
                "invoice_day_of_week": "4",
                "invoice_prefix": "MF",
                "bank_account_name": "",
                "invoice_payment_terms_days": "14",
            },
        )
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.invoice_day_of_week, 4)

    def test_invalid_day_of_week_ignored(self) -> None:
        self.client.post(
            self.url,
            {
                "invoice_day_of_week": "99",
                "invoice_prefix": "MF",
                "bank_account_name": "",
                "invoice_payment_terms_days": "14",
            },
        )
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.invoice_day_of_week, 0)

    # --- Betalingsherinneringen -------------------------------------------

    REMINDER_DEFAULTS = {
        "reminder_1_days_after_due": "1",
        "reminder_2_days_after_r1": "14",
        "dunning_days_after_r2": "7",
    }

    def _post_facturatie(self, **extra: str) -> Any:
        payload = {
            "invoice_day_of_week": "0",
            "invoice_prefix": "MF",
            "bank_account_name": "",
            "invoice_payment_terms_days": "14",
            **self.REMINDER_DEFAULTS,
        }
        payload.update(extra)
        return self.client.post(self.url, payload)

    def test_get_shows_reminder_fields(self) -> None:
        response = self.client.get(self.url)
        self.assertContains(response, "payment_reminders_enabled")
        self.assertContains(response, "reminder_1_days_after_due")
        self.assertContains(response, "reminder_2_days_after_r1")
        self.assertContains(response, "dunning_days_after_r2")

    def test_enabling_reminders_stamps_activation_moment(self) -> None:
        """Aanzetten zet het tijdstempel: dat is tevens de activeringsgrens."""
        before = timezone.now()
        self._post_facturatie(payment_reminders_enabled="on")
        self.tenant.refresh_from_db()
        self.assertIsNotNone(self.tenant.payment_reminders_enabled_at)
        assert self.tenant.payment_reminders_enabled_at is not None
        self.assertGreaterEqual(self.tenant.payment_reminders_enabled_at, before)

    def test_saving_again_keeps_existing_activation_moment(self) -> None:
        """Een gewone opslag-actie mag de lopende ladder niet verschuiven."""
        original = timezone.now() - timedelta(days=30)
        self.tenant.payment_reminders_enabled_at = original
        self.tenant.save(update_fields=["payment_reminders_enabled_at"])

        self._post_facturatie(payment_reminders_enabled="on")

        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.payment_reminders_enabled_at, original)

    def test_disabling_reminders_clears_activation_moment(self) -> None:
        self.tenant.payment_reminders_enabled_at = timezone.now()
        self.tenant.save(update_fields=["payment_reminders_enabled_at"])

        self._post_facturatie()

        self.tenant.refresh_from_db()
        self.assertIsNone(self.tenant.payment_reminders_enabled_at)

    def test_reenabling_refreshes_activation_moment(self) -> None:
        """Uit-en-weer-aan vernieuwt de grens, zodat de pauze geen inhaalgolf geeft."""
        original = timezone.now() - timedelta(days=30)
        self.tenant.payment_reminders_enabled_at = original
        self.tenant.save(update_fields=["payment_reminders_enabled_at"])

        self._post_facturatie()
        self._post_facturatie(payment_reminders_enabled="on")

        self.tenant.refresh_from_db()
        assert self.tenant.payment_reminders_enabled_at is not None
        self.assertGreater(self.tenant.payment_reminders_enabled_at, original)

    def test_save_reminder_schedule(self) -> None:
        self._post_facturatie(
            payment_reminders_enabled="on",
            reminder_1_days_after_due="3",
            reminder_2_days_after_r1="10",
            dunning_days_after_r2="5",
        )
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.reminder_1_days_after_due, 3)
        self.assertEqual(self.tenant.reminder_2_days_after_r1, 10)
        self.assertEqual(self.tenant.dunning_days_after_r2, 5)

    def test_zero_days_rejected(self) -> None:
        """0 dagen zou de 2e herinnering op dezelfde dag laten vallen."""
        self._post_facturatie(
            payment_reminders_enabled="on",
            reminder_2_days_after_r1="0",
        )
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.reminder_2_days_after_r1, 14)
        self.assertIsNone(self.tenant.payment_reminders_enabled_at)

    def test_days_above_max_rejected(self) -> None:
        self._post_facturatie(
            payment_reminders_enabled="on",
            reminder_1_days_after_due="366",
        )
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.reminder_1_days_after_due, 1)
        self.assertIsNone(self.tenant.payment_reminders_enabled_at)

    def test_enabled_without_schedule_rejected(self) -> None:
        """Aan zetten zonder compleet schema is ongeldige staat, niet stil hersteld."""
        form = FacturatieForm(
            {
                "payment_reminders_enabled": "on",
                "reminder_1_days_after_due": "",
                "reminder_2_days_after_r1": "",
                "dunning_days_after_r2": "",
            },
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())

    def test_disabled_without_schedule_allowed(self) -> None:
        """Met de automaat uit hoeven de dagen-velden niet ingevuld te zijn."""
        form = FacturatieForm(
            {
                "reminder_1_days_after_due": "",
                "reminder_2_days_after_r1": "",
                "dunning_days_after_r2": "",
            },
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_reminder_change_is_logged(self) -> None:
        self._post_facturatie(payment_reminders_enabled="on")
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="settings_updated",
                target_label="Tab: facturatie",
            ).exists()
        )

    def _create_account(self, name: str, frequency: str) -> CustomerAccount:
        user = User.objects.create_user(username=f"{name}@test.com", email=f"{name}@test.com")
        customer = Customer.objects.create(
            tenant=self.tenant,
            name=name,
            email=f"{name}@test.com",
            price_category=self.price_category,
        )
        return CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
            is_active=True,
            invoice_frequency=frequency,
        )

    def test_frequency_summary_shown(self) -> None:
        """Facturatie-overzicht shows counts per frequency."""
        self._create_account("wk1", "weekly")
        self._create_account("wk2", "weekly")
        self._create_account("mnd", "monthly")

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Facturatie-overzicht")
        self.assertContains(response, "Wekelijks")
        self.assertContains(response, "Maandelijks")

    def test_frequency_summary_excludes_inactive(self) -> None:
        """Inactive accounts are not counted in frequency summary."""
        acc = self._create_account("inact", "weekly")
        acc.is_active = False
        acc.save(update_fields=["is_active"])

        response = self.client.get(self.url)
        self.assertNotContains(response, "Facturatie-overzicht")

    def test_frequency_summary_total(self) -> None:
        """Summary total matches sum of all active accounts."""
        self._create_account("a1", "weekly")
        self._create_account("a2", "biweekly")
        self._create_account("a3", "monthly")

        response = self.client.get(self.url)
        self.assertContains(response, "3")
        self.assertContains(response, "klanten met account")
