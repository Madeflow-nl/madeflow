"""checkout-config levert de toeslag kleine bestelling (docs/features/kleine-bestelling-toeslag.md)."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.services.kleine_bestelling import toeslag_voor_weergave
from products.models import PriceCategory


class CheckoutConfigToeslagTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.klant_user = User.objects.create_user(username="ineke", password="x")
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        self.account = CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            small_order_threshold=15,
            small_order_fee=Decimal("5.00"),
        )

    def _config(self) -> object:
        return self.api.get("/api/checkout-config/").json()["kleine_bestelling"]

    def test_ingelogd_account_met_toeslag(self) -> None:
        self.api.force_login(self.klant_user)
        self.assertEqual(self._config(), {"grens": 15, "bedrag": "5.00", "vat_rate": "9.00"})

    def test_zonder_instelling_null(self) -> None:
        self.account.small_order_fee = None
        self.account.save()
        self.api.force_login(self.klant_user)
        self.assertIsNone(self._config())

    def test_gast_null(self) -> None:
        self.assertIsNone(self._config())

    def test_excl_categorie_toont_excl_bedrag(self) -> None:
        b2b = PriceCategory.objects.create(
            tenant=self.tenant, slug="b2b", name="B2B", display_incl_vat=False
        )
        weergave = toeslag_voor_weergave(self.tenant, self.account, b2b)
        assert weergave is not None
        self.assertEqual(weergave["bedrag"], "4.59")


class CheckoutConfigToeslagTenantTests(TwoTenantTestCase):
    def test_account_van_andere_bakkerij_ziet_geen_toeslag(self) -> None:
        vreemd = User.objects.create_user(username="vreemd", password="x")
        klant = Customer.objects.create(tenant=self.other_tenant, name="Vreemd")
        CustomerAccount.objects.create(
            user=vreemd,
            customer=klant,
            tenant=self.other_tenant,
            small_order_threshold=15,
            small_order_fee=Decimal("5.00"),
        )
        api = APIClient()
        api.force_login(vreemd)
        self.assertIsNone(api.get("/api/checkout-config/").json()["kleine_bestelling"])
