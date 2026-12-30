"""Een klantaccount van bakkerij A geeft geen prijs of korting bij bakkerij B.

Beveiligingscheck 16 nov 2026: een sessie is niet aan een host gebonden, dus een klant
van A kan zijn sessiecookie op de webshop van B zetten. Daar mag zijn account (met
prijscategorie en kortingspercentage) niet meetellen: hij is er een gewone gast.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.http import HttpRequest
from django.test import RequestFactory
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from accounts.utils import get_customer_account
from api.serializers import OrderLineInputSerializer
from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from orders.services.webshop_checkout import _eigen_account, resolve_checkout_price_context
from products.models import PriceCategory, Product, ProductPrice


class VreemdKlantaccountTest(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        # Bakkerij A (self.tenant): zakelijke klant met eigen prijscategorie en korting.
        zakelijk_a = PriceCategory.objects.create(
            tenant=self.tenant, slug="horeca", name="Horeca", display_incl_vat=False
        )
        self.klant_user = User.objects.create_user(
            username="klant@a.example", email="klant@a.example", password="geheim-12345"
        )
        klant_a = Customer.objects.create(
            tenant=self.tenant,
            name="Klant van A",
            email="klant@a.example",
            price_category=zakelijk_a,
        )
        self.account_a = CustomerAccount.objects.create(
            user=self.klant_user,
            customer=klant_a,
            tenant=self.tenant,
            is_active=True,
            discount_percentage=Decimal("100"),
        )
        # Bakkerij B (self.other_tenant): dezelfde slug bestaat, met een lage prijs.
        self.zakelijk_b = PriceCategory.objects.create(
            tenant=self.other_tenant, slug="horeca", name="Horeca", display_incl_vat=False
        )
        self.brood_b = Product.objects.create(
            tenant=self.other_tenant, name="Brood van B", sku="B-001", weight_grams=800
        )
        ProductPrice.objects.create(
            product=self.brood_b, category=self.other_price_category, price=Decimal("6.50")
        )
        ProductPrice.objects.create(
            product=self.brood_b, category=self.zakelijk_b, price=Decimal("1.00")
        )

    def _request(self, tenant: Tenant) -> HttpRequest:
        request = RequestFactory().get("/")
        request.user = self.klant_user
        request.tenant = tenant  # type: ignore[attr-defined]
        return request

    def test_account_telt_bij_de_eigen_bakkerij(self) -> None:
        self.assertEqual(get_customer_account(self._request(self.tenant)), self.account_a)

    def test_account_telt_niet_bij_een_andere_bakkerij(self) -> None:
        self.assertIsNone(get_customer_account(self._request(self.other_tenant)))

    def test_account_telt_niet_zonder_bakkerij(self) -> None:
        request = RequestFactory().get("/")
        request.user = self.klant_user
        self.assertIsNone(get_customer_account(request))

    def test_prijscontext_negeert_een_vreemd_account(self) -> None:
        categorie, slug, _ = resolve_checkout_price_context(
            tenant=self.other_tenant, account=self.account_a, pickup_location_id=None
        )
        self.assertNotEqual(slug, "horeca")
        self.assertEqual(slug, "retail")
        self.assertTrue(categorie is None or categorie.tenant_id == self.other_tenant.pk)

    def test_prijscontext_gebruikt_het_eigen_account(self) -> None:
        categorie, slug, _ = resolve_checkout_price_context(
            tenant=self.tenant, account=self.account_a, pickup_location_id=None
        )
        self.assertEqual(slug, "horeca")
        assert categorie is not None
        self.assertEqual(categorie.tenant_id, self.tenant.pk)

    def test_catalogus_van_b_toont_de_gewone_prijs(self) -> None:
        api = APIClient()
        api.force_login(self.klant_user)
        antwoord = api.get("/api/products/", HTTP_HOST=self.OTHER_DOMAIN)
        self.assertEqual(antwoord.status_code, 200)
        prijzen = {rij["name"]: rij["price"] for rij in antwoord.json()}
        self.assertEqual(prijzen, {"Brood van B": "6.50"})

    def test_bestelfunctie_ziet_een_vreemd_account_als_gast(self) -> None:
        self.assertIsNone(_eigen_account(self.other_tenant, self.account_a))
        self.assertEqual(_eigen_account(self.tenant, self.account_a), self.account_a)
        self.assertIsNone(_eigen_account(self.tenant, None))

    def test_tekstcontrole_verraadt_niets_over_een_product_van_een_andere_bakkerij(self) -> None:
        # Brood van B staat geen tekst toe. Op de host van A mag dat niet uitlekken.
        regel = {"product_id": self.brood_b.pk, "quantity": 1, "custom_text": "x" * 400}
        op_a = OrderLineInputSerializer(data=regel, context={"request": self._request(self.tenant)})
        self.assertTrue(op_a.is_valid(), op_a.errors)
        op_b = OrderLineInputSerializer(
            data=regel, context={"request": self._request(self.other_tenant)}
        )
        self.assertFalse(op_b.is_valid())
        self.assertIn("custom_text", op_b.errors)
