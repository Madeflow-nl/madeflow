"""Tests voor de e-mailvoorkeuren-velden + token-rotatie op Customer."""

from __future__ import annotations

from django.db import IntegrityError, transaction

from core.test_base import MadeFlowTestCase
from customers.models import Customer


class EmailPreferenceFieldTests(MadeFlowTestCase):
    def _make_customer(self, email: str = "klant@example.com") -> Customer:
        return Customer.objects.create(
            tenant=self.tenant,
            name="Nieuwe Klant",
            email=email,
        )

    def test_defaults_aan_en_token_gevuld(self) -> None:
        """Een nieuwe klant heeft beide toggles aan en een gevuld token."""
        customer = self._make_customer()
        self.assertTrue(customer.baking_reminder_enabled)
        self.assertTrue(customer.review_request_enabled)
        self.assertIsNotNone(customer.email_pref_token)

    def test_twee_klanten_verschillende_tokens(self) -> None:
        first = self._make_customer("a@example.com")
        second = self._make_customer("b@example.com")
        self.assertNotEqual(first.email_pref_token, second.email_pref_token)
        # ook de fixture-klant heeft een eigen token
        self.assertNotEqual(self.customer.email_pref_token, first.email_pref_token)

    def test_token_roteert_bij_emailwijziging(self) -> None:
        customer = self._make_customer("oud@example.com")
        old_token = customer.email_pref_token

        customer.email = "nieuw@example.com"
        customer.save()
        customer.refresh_from_db()

        self.assertNotEqual(customer.email_pref_token, old_token)

    def test_token_roteert_ook_bij_partiele_save_met_email(self) -> None:
        """Bij save(update_fields=['email']) wordt het token mee-geroteerd en gepersisteerd."""
        customer = self._make_customer("oud@example.com")
        old_token = customer.email_pref_token

        customer.email = "nieuw@example.com"
        customer.save(update_fields=["email"])
        customer.refresh_from_db()

        self.assertNotEqual(customer.email_pref_token, old_token)

    def test_token_blijft_gelijk_bij_andere_veldwijziging(self) -> None:
        customer = self._make_customer()
        old_token = customer.email_pref_token

        customer.name = "Andere Naam"
        customer.save()
        customer.refresh_from_db()

        self.assertEqual(customer.email_pref_token, old_token)

    def test_token_blijft_gelijk_bij_partiele_save_zonder_email(self) -> None:
        customer = self._make_customer()
        old_token = customer.email_pref_token

        customer.note = "telefonisch contact gehad"
        customer.save(update_fields=["note"])
        customer.refresh_from_db()

        self.assertEqual(customer.email_pref_token, old_token)


class EmailPreferenceTokenConstraintTests(MadeFlowTestCase):
    def test_zelfde_token_op_twee_klanten_weigert(self) -> None:
        first = Customer.objects.create(
            tenant=self.tenant, name="Eerste", email="eerste@example.com"
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            Customer.objects.create(
                tenant=self.tenant,
                name="Tweede",
                email="tweede@example.com",
                email_pref_token=first.email_pref_token,
            )

    def test_token_leeg_maken_weigert(self) -> None:
        customer = Customer.objects.create(
            tenant=self.tenant, name="Leeg", email="leeg@example.com"
        )
        # bewust een ongeldige staat forceren om de DB not-null-constraint te testen
        customer.email_pref_token = None  # type: ignore[assignment]
        with self.assertRaises(IntegrityError), transaction.atomic():
            customer.save()
