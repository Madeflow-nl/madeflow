from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.db import IntegrityError

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from customers.services.customer_lookup import (
    find_or_create_customer_by_email,
    get_or_create_customer_by_email,
)
from products.models import PriceCategory


class GetOrCreateCustomerByEmailTests(MadeFlowTestCase):
    """get_or_create_customer_by_email: create, casing-hergebruik, race, tenant-isolatie."""

    def test_creates_new_customer(self) -> None:
        customer = get_or_create_customer_by_email(
            tenant=self.tenant, name="Nieuwe Klant", email="nieuw@example.com", phone="0611111111"
        )
        self.assertEqual(customer.email, "nieuw@example.com")
        self.assertEqual(customer.tenant, self.tenant)

    def test_reuses_existing_case_insensitive(self) -> None:
        existing = Customer.objects.create(
            tenant=self.tenant, name="Bestaand", email="MixedCase@Example.com"
        )
        customer = get_or_create_customer_by_email(
            tenant=self.tenant, name="X", email="mixedcase@example.com", phone=""
        )
        self.assertEqual(customer.pk, existing.pk)

    def test_existing_customer_is_never_mutated(self) -> None:
        """Hergebruik overschrijft naam of telefoon van het bestaande record niet."""
        existing = Customer.objects.create(
            tenant=self.tenant, name="Bestaand", email="blijft@example.com", phone="0611111111"
        )
        get_or_create_customer_by_email(
            tenant=self.tenant, name="Andere Naam", email="blijft@example.com", phone="0622222222"
        )
        existing.refresh_from_db()
        self.assertEqual(existing.name, "Bestaand")
        self.assertEqual(existing.phone, "0611111111")

    @patch("customers.services.customer_lookup.Customer")
    def test_integrity_error_race_returns_existing(self, mock_customer: MagicMock) -> None:
        """Race: eerste lookup mist, create botst op de constraint, tweede lookup vindt 'm."""
        existing = MagicMock()
        first = mock_customer.objects.for_tenant.return_value.filter.return_value.first
        first.side_effect = [None, existing]
        mock_customer.objects.create.side_effect = IntegrityError("duplicate")

        result = get_or_create_customer_by_email(
            tenant=self.tenant, name="Race", email="race@example.com", phone=""
        )
        self.assertIs(result, existing)

    def test_cross_tenant_customer_not_reused(self) -> None:
        """Een klant met hetzelfde e-mailadres bij een andere tenant wordt niet hergebruikt."""
        other = Tenant.objects.create(name="Andere Bakker", slug="ander-lookup")
        # Customer.save() koppelt de retail-categorie van de tenant; die moet bestaan.
        PriceCategory.objects.get_or_create(
            slug="retail", tenant=other, defaults={"name": "Retail"}
        )
        Customer.objects.create(tenant=other, name="A", email="shared@example.com")

        customer = get_or_create_customer_by_email(
            tenant=self.tenant, name="B", email="shared@example.com", phone=""
        )
        self.assertEqual(customer.tenant, self.tenant)

    def test_find_or_create_reports_whether_record_is_new(self) -> None:
        """De aangemaakt-vlag is alleen True voor een record dat dit verzoek maakte."""
        _, nieuw = find_or_create_customer_by_email(
            tenant=self.tenant, name="N", email="vlag@example.com", phone=""
        )
        _, opnieuw = find_or_create_customer_by_email(
            tenant=self.tenant, name="N", email="VLAG@example.com", phone=""
        )
        self.assertTrue(nieuw)
        self.assertFalse(opnieuw)
