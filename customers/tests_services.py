from __future__ import annotations

from django.test import TestCase

from core.models import Tenant
from customers.models import Address, Customer
from customers.services import upsert_customer_address
from products.models import PriceCategory


class UpsertCustomerAddressTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.retail, _ = PriceCategory.objects.get_or_create(
            slug="retail", tenant=self.tenant, defaults={"name": "Retail"}
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
            price_category=self.retail,
        )

    def test_creates_address_with_meaningful_data(self) -> None:
        data = {"address_1": "Hoofdstraat 1", "postcode": "1234AB", "city": "Amsterdam"}
        result = upsert_customer_address(self.customer, Address.KIND_BILLING, data)
        assert result is not None
        self.assertEqual(result.address_1, "Hoofdstraat 1")
        self.assertEqual(result.postcode, "1234AB")
        self.assertEqual(result.city, "Amsterdam")
        self.assertEqual(Address.objects.filter(customer=self.customer).count(), 1)

    def test_updates_existing_address(self) -> None:
        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_BILLING,
            address_1="Oude Straat 1",
            city="Utrecht",
        )
        data = {"address_1": "Nieuwe Straat 5", "city": "Rotterdam"}
        result = upsert_customer_address(self.customer, Address.KIND_BILLING, data)
        assert result is not None
        self.assertEqual(result.address_1, "Nieuwe Straat 5")
        self.assertEqual(result.city, "Rotterdam")
        self.assertEqual(Address.objects.filter(customer=self.customer).count(), 1)

    def test_empty_data_returns_none(self) -> None:
        result = upsert_customer_address(self.customer, Address.KIND_BILLING, {})
        self.assertIsNone(result)
        self.assertEqual(Address.objects.filter(customer=self.customer).count(), 0)

    def test_empty_data_deletes_existing_address(self) -> None:
        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_BILLING,
            address_1="Te Verwijderen 1",
        )
        result = upsert_customer_address(self.customer, Address.KIND_BILLING, {})
        self.assertIsNone(result)
        self.assertEqual(Address.objects.filter(customer=self.customer).count(), 0)

    def test_company_only_is_meaningful(self) -> None:
        data = {"company": "Bakkerij BV"}
        result = upsert_customer_address(self.customer, Address.KIND_BILLING, data)
        assert result is not None
        self.assertEqual(result.company, "Bakkerij BV")

    def test_address_1_only_is_meaningful(self) -> None:
        data = {"address_1": "Kerkstraat 10"}
        result = upsert_customer_address(self.customer, Address.KIND_SHIPPING, data)
        assert result is not None
        self.assertEqual(result.address_1, "Kerkstraat 10")

    def test_postcode_only_is_not_meaningful(self) -> None:
        data = {"postcode": "1234AB", "city": "Amsterdam"}
        result = upsert_customer_address(self.customer, Address.KIND_BILLING, data)
        self.assertIsNone(result)
        self.assertEqual(Address.objects.filter(customer=self.customer).count(), 0)

    def test_billing_and_shipping_independent(self) -> None:
        billing_data = {"address_1": "Factuurstraat 1"}
        shipping_data = {"address_1": "Verzendstraat 2"}
        billing = upsert_customer_address(self.customer, Address.KIND_BILLING, billing_data)
        shipping = upsert_customer_address(self.customer, Address.KIND_SHIPPING, shipping_data)
        assert billing is not None
        assert shipping is not None
        self.assertEqual(Address.objects.filter(customer=self.customer).count(), 2)
        self.assertEqual(billing.address_1, "Factuurstraat 1")
        self.assertEqual(shipping.address_1, "Verzendstraat 2")
