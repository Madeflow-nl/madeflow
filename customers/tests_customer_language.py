"""Een klantvoorkeur wijzigt geen identiteit of e-mailtoestemming."""

from __future__ import annotations

from django.db import IntegrityError, transaction

from core.language_policy import resolve_interactive_language
from core.test_base import TwoTenantTestCase
from customers.models import Customer


class CustomerLanguageTests(TwoTenantTestCase):
    def test_new_customer_follows_released_tenant_default(self) -> None:
        self.assertEqual(self.customer.language_preference, "")
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "de"
        self.assertEqual(
            resolve_interactive_language(self.tenant, self.customer.language_preference), "de"
        )

    def test_language_only_save_preserves_email_token_and_other_customer(self) -> None:
        token, email = self.customer.email_pref_token, self.customer.email
        self.customer.language_preference = "fr"
        self.customer.email = "not-persisted@example.com"
        self.customer.save(update_fields=["language_preference"])
        self.customer.refresh_from_db()
        self.other_customer.refresh_from_db()
        self.assertEqual(self.customer.language_preference, "fr")
        self.assertEqual(self.customer.email_pref_token, token)
        self.assertEqual(self.customer.email, email)
        self.assertEqual(self.other_customer.language_preference, "")

    def test_unknown_language_cannot_be_stored(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            Customer.objects.for_tenant(self.tenant).filter(pk=self.customer.pk).update(
                language_preference="es"
            )
