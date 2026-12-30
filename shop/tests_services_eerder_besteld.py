"""Eerder besteld: eigen klant en eigen winkel, één query (docs/features/winkelweergave.md)."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import Product
from shop.services.eerder_besteld import eerder_besteld


class EerderBesteldTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(tenant=self.tenant, name="Brood", is_active=True)
        self.koffie = Product.objects.create(tenant=self.tenant, name="Koffie", is_active=True)
        self.zak = Product.objects.create(
            tenant=self.tenant, name="Koffie", variant_name="1 kg", parent=self.koffie
        )

    def _order(self, customer: Customer, *producten: Product, status: str = "completed") -> Order:
        order = Order.objects.create(
            tenant=customer.tenant,
            customer=customer,
            order_date=timezone.now(),
            total=Decimal("1"),
            status=status,
        )
        for p in producten:
            OrderLine.objects.create(
                order=order,
                product=p,
                quantity=2,
                unit_price=Decimal("1"),
                total_price=Decimal("2"),
            )
        return order

    def test_laatst_eerst_met_aantal_keer(self) -> None:
        self._order(self.customer, self.brood, self.zak)
        self._order(self.customer, self.brood)
        self._order(self.customer, self.koffie, status="cancelled")
        with self.assertNumQueries(1):
            uit = eerder_besteld(self.tenant, self.customer)
        self.assertEqual(uit, [{"id": self.brood.pk, "keer": 2}, {"id": self.koffie.pk, "keer": 1}])

    def test_andere_klant_en_winkel_tellen_niet(self) -> None:
        ander = Customer.objects.create(tenant=self.tenant, name="Ander", email="ander@x.nl")
        self._order(ander, self.brood)
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Vreemd", is_active=True)
        self._order(self.other_customer, vreemd)
        self.assertEqual(eerder_besteld(self.tenant, self.customer), [])

    def test_hooguit_zes(self) -> None:
        producten = [
            Product.objects.create(tenant=self.tenant, name=f"P{i}", is_active=True)
            for i in range(8)
        ]
        self._order(self.customer, *producten)
        self.assertEqual(len(eerder_besteld(self.tenant, self.customer)), 6)

    def test_pagina_alleen_ingelogd_bij_rijen(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(
            webshop_dag_vooraf=False, winkel_weergave="rijen"
        )
        self._order(self.customer, self.brood)
        gast = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertIsNone(gast.context["eerder_besteld"])
        self.assertNotContains(gast, "winkel-eerder")
        klant = User.objects.create_user(username="klant@x.nl", password="x")
        CustomerAccount.objects.create(user=klant, customer=self.customer, tenant=self.tenant)
        browser = Client()
        browser.force_login(klant)
        pagina = browser.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(pagina.context["eerder_besteld"], [{"id": self.brood.pk, "keer": 1}])
        self.assertContains(pagina, '<script id="winkel-eerder" type="application/json">')
