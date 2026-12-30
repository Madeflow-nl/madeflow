"""Tests voor de Prijscategorieen-settingstab: afwijker-telling per klantgroep.

Dekt de Optie-A-telling (#14): per categorie het aantal afwijkende klanten in de
context, met uitsluiting van inactieve/gearchiveerde klanten (beslissing 2) en
tenant-isolatie.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.urls import reverse

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from products.models import PriceCategory


class PrijscategorieenAfwijkerTellingTests(MadeFlowTestCase):
    """`override_count` per categorie in de PrijscategorieenSettingsView-context."""

    def setUp(self) -> None:
        super().setUp()
        # self.price_category (retail) bestaat al; tweede groep voor de telling.
        self.wholesale = PriceCategory.objects.create(
            tenant=self.tenant, slug="wholesale", name="Wholesale"
        )

    def _account(
        self,
        suffix: str,
        category: PriceCategory,
        *,
        is_active: bool = True,
        archived: bool = False,
        **override_kwargs: object,
    ) -> Customer:
        user = User.objects.create_user(username=f"a-{suffix}", password="x")
        customer = Customer.objects.create(
            tenant=self.tenant,
            name=f"Klant {suffix}",
            email=f"{suffix}@example.com",
            price_category=category,
            is_archived=archived,
        )
        CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=self.tenant,
            is_active=is_active,
            **override_kwargs,
        )
        return customer

    def _counts(self) -> dict[int, int]:
        url = reverse("core:settings_tab", kwargs={"tab": "prijscategorieen"})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        return {c.pk: c.override_count for c in resp.context["price_categories"]}

    def test_telling_per_categorie(self) -> None:
        self._account("o1", self.wholesale, fulfilment_mode_override="pickup_only")
        self._account("o2", self.wholesale, order_cutoff_days_override=2)
        self._account("plain", self.wholesale)  # account zonder override
        counts = self._counts()
        self.assertEqual(counts[self.wholesale.pk], 2)
        self.assertEqual(counts[self.price_category.pk], 0)

    def test_inactief_en_gearchiveerd_tellen_niet_mee(self) -> None:
        self._account(
            "inactief", self.wholesale, is_active=False, fulfilment_mode_override="pickup_only"
        )
        self._account(
            "archived", self.wholesale, archived=True, fulfilment_mode_override="pickup_only"
        )
        self._account("actief", self.wholesale, fulfilment_mode_override="pickup_only")
        self.assertEqual(self._counts()[self.wholesale.pk], 1)

    def test_tenant_isolatie(self) -> None:
        self._account("a", self.wholesale, fulfilment_mode_override="pickup_only")
        # Override bij een tweede tenant mag de telling van tenant A niet beinvloeden.
        other_tenant = Tenant.objects.create(
            name="Andere", slug="ander-settings", domain="ander-settings.nl", domain_verified=True
        )
        other_cat = PriceCategory.objects.create(
            tenant=other_tenant, slug="wholesale", name="Wholesale"
        )
        other_user = User.objects.create_user(username="other-settings", password="x")
        other_customer = Customer.objects.create(
            tenant=other_tenant,
            name="Andere override",
            email="o@example.com",
            price_category=other_cat,
        )
        CustomerAccount.objects.create(
            user=other_user,
            customer=other_customer,
            tenant=other_tenant,
            fulfilment_mode_override="pickup_only",
        )
        counts = self._counts()
        self.assertEqual(counts[self.wholesale.pk], 1)
        self.assertNotIn(other_cat.pk, counts)
