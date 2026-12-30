"""Taalvoorkeur is uitsluitend via de actuele eigen accountbinding leesbaar."""

from __future__ import annotations

from django.contrib.auth.models import AnonymousUser

from accounts.models import CustomerAccount
from accounts.services.customer_language import get_language_customer
from core.test_base import TwoTenantTestCase


class LanguageCustomerBindingTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = CustomerAccount.objects.create(
            tenant=self.tenant, user=self.user, customer=self.customer
        )
        self.customer.language_preference = "fr"
        self.customer.save(update_fields=["language_preference"])

    def test_own_customer_is_loaded_in_one_query(self) -> None:
        with self.assertNumQueries(1):
            customer = get_language_customer(tenant=self.tenant, user=self.user)
            self.assertIsNotNone(customer)
            assert customer is not None
            self.assertEqual(customer.pk, self.customer.pk)
            self.assertEqual(customer.language_preference, "fr")

    def test_other_tenant_or_user_cannot_read_preference(self) -> None:
        self.assertIsNone(get_language_customer(tenant=self.other_tenant, user=self.user))
        self.assertIsNone(get_language_customer(tenant=self.tenant, user=self.other_user))

    def test_email_match_without_account_binding_is_insufficient(self) -> None:
        self.other_user.email = self.customer.email
        self.other_user.save(update_fields=["email"])
        self.assertIsNone(get_language_customer(tenant=self.tenant, user=self.other_user))

    def test_misbound_customer_is_rejected_from_both_tenants(self) -> None:
        self.account.customer = self.other_customer
        self.account.save(update_fields=["customer"])
        self.assertIsNone(get_language_customer(tenant=self.tenant, user=self.user))
        self.assertIsNone(get_language_customer(tenant=self.other_tenant, user=self.user))

    def test_inactive_account_is_rejected(self) -> None:
        self.account.is_active = False
        self.account.save(update_fields=["is_active"])
        self.assertIsNone(get_language_customer(tenant=self.tenant, user=self.user))

    def test_stale_user_object_cannot_bypass_database_deactivation(self) -> None:
        type(self.user).objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertTrue(self.user.is_active)
        self.assertIsNone(get_language_customer(tenant=self.tenant, user=self.user))

    def test_anonymous_user_needs_no_lookup(self) -> None:
        with self.assertNumQueries(0):
            self.assertIsNone(get_language_customer(tenant=self.tenant, user=AnonymousUser()))
