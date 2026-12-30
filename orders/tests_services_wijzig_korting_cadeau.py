"""Klantwijziging: de accountkorting geldt alleen als die bij plaatsen gold.

Aanleiding (Wilma, 26 nov 2026): een klant met 100% accountkorting bestelde als gast en
betaalde de gewone prijs. Bij wijzigen kreeg een extra brood toch de korting (EUR 0).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine
from orders.services.customer_line_pricing import account_voor_bestelling, price_customer_lines
from orders.services.order_create import OrderLineInput, create_order
from orders.tests_services_kleine_bestelling import ADRES, BEZORGDAG, _ToeslagBase
from products.models import Product, ProductPrice


class AccountkortingBijWijzigenTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            discount_percentage=Decimal("100.00"),
        )
        self.brood = self._product("Brood", "10.00")
        self.extra = self._product("Extra", "5.00")

    def _product(self, naam: str, prijs: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, sku=naam.lower(), is_active=True
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal(prijs)
        )
        return product

    def _order(self, stukprijs: str) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal(stukprijs),
        )
        OrderLine.objects.create(
            order=order,
            product=self.brood,
            quantity=1,
            unit_price=Decimal(stukprijs),
            total_price=Decimal(stukprijs),
            total_tax=Decimal("0"),
            tax_rate=Decimal("0"),
        )
        return order

    def _prijs_extra(self, order: Order) -> Decimal:
        plan = price_customer_lines(order, [(self.brood.pk, 1), (self.extra.pk, 1)])
        regel = next(r for r in plan["lines"] if r["product_id"] == self.extra.pk)
        return Decimal(regel["unit_price"])

    def test_gastbestelling_krijgt_bij_wijzigen_geen_accountkorting(self) -> None:
        order = self._order("10.00")
        self.assertEqual(self._prijs_extra(order), Decimal("5.00"))
        self.assertIsNone(account_voor_bestelling(order, self.account))

    def test_bestelling_met_korting_houdt_de_korting(self) -> None:
        order = self._order("0.00")
        self.assertEqual(self._prijs_extra(order), Decimal("0.00"))
        self.assertEqual(account_voor_bestelling(order, self.account), self.account)

    def test_gedeeltelijke_korting_volgt_de_bestaande_regels(self) -> None:
        self.account.discount_percentage = Decimal("10.00")
        self.account.save(update_fields=["discount_percentage"])
        self.assertEqual(self._prijs_extra(self._order("9.00")), Decimal("4.50"))
        self.assertEqual(self._prijs_extra(self._order("10.00")), Decimal("5.00"))

    def test_zonder_vergelijkbare_regel_blijft_het_account(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )
        self.assertEqual(account_voor_bestelling(order, self.account), self.account)

    def _met_vastlegging(self, stukprijs: str, gold: bool | None) -> Order:
        order = self._order(stukprijs)
        Order.objects.filter(pk=order.pk).update(accountkorting_bij_plaatsen=gold)
        order.refresh_from_db()
        return order

    def test_vastgelegd_zonder_korting_wint_van_de_regels(self) -> None:
        order = self._met_vastlegging("0.00", False)
        self.assertEqual(self._prijs_extra(order), Decimal("5.00"))

    def test_vastgelegd_met_korting_wint_van_de_regels(self) -> None:
        order = self._met_vastlegging("10.00", True)
        self.assertEqual(self._prijs_extra(order), Decimal("0.00"))

    def test_oude_bestelling_telt_nulregel_en_optieregel_niet(self) -> None:
        """Een recept (EUR 0) en een regel met optietoeslag wijken om een andere reden af."""
        order = self._order("10.00")
        recept = self._product("Recept", "4.00")
        optie = self._product("Optie", "2.75")
        for product, prijs, opties in (
            (recept, "0.00", []),
            (optie, "0.25", [{"name": "Gesneden", "price": "0.25"}]),
        ):
            OrderLine.objects.create(
                order=order,
                product=product,
                quantity=1,
                unit_price=Decimal(prijs),
                total_price=Decimal(prijs),
                total_tax=Decimal("0"),
                tax_rate=Decimal("0"),
                selected_options=opties,
            )
        plan = price_customer_lines(
            order,
            [(self.brood.pk, 1), (recept.pk, 1), (optie.pk, 1), (self.extra.pk, 1)],
        )
        regel = next(r for r in plan["lines"] if r["product_id"] == self.extra.pk)
        self.assertEqual(Decimal(regel["unit_price"]), Decimal("5.00"))


class VastleggingEnToeslagTests(_ToeslagBase):
    """``create_order`` legt vast of de korting gold; wijzigen met toeslag blijft werken."""

    def setUp(self) -> None:
        super().setUp()
        self.account.discount_percentage = Decimal("10")
        self.account.save(update_fields=["discount_percentage"])

    def _plaats(self, account: CustomerAccount | None) -> Order:
        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.brood.pk, quantity=16)],
            fulfilment_type="delivery",
            delivery_date=BEZORGDAG,
            shipping_address=ADRES,
            payment_method="cod",
            tenant=self.tenant,
            account=account,
        )
        return order

    def _wijzig(self, order: Order, regels: list[tuple[int, int]]) -> Any:
        api = APIClient()
        api.force_authenticate(user=self.user)
        url = reverse("api:order-edit-update-lines", args=[order.id])
        payload = {"lines": [{"product_id": pid, "quantity": qty} for pid, qty in regels]}
        return api.post(url, data=json.dumps(payload), content_type="application/json")

    def test_create_order_legt_vast_of_de_korting_gold(self) -> None:
        self.assertTrue(self._plaats(self.account).accountkorting_bij_plaatsen)
        self.assertFalse(self._plaats(None).accountkorting_bij_plaatsen)

    def test_gastbestelling_onder_de_toeslaggrens_wijzigen(self) -> None:
        """De toeslag leest het echte account, ook als de korting niet geldt."""
        order = self._plaats(None)
        resp = self._wijzig(order, [(self.brood.pk, 13), (self.bezorgen.pk, 1)])
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_kortingsbestelling_onder_de_toeslaggrens_wijzigen(self) -> None:
        order = self._plaats(self.account)
        resp = self._wijzig(order, [(self.brood.pk, 13), (self.bezorgen.pk, 1)])
        self.assertEqual(resp.status_code, 200, resp.content)


@override_settings(ROOT_URLCONF="shop.urls")
class CatalogusBestellingParameterTests(_ToeslagBase):
    def test_geen_ascii_cijfer_laat_de_prijs_ongemoeid(self) -> None:
        self.client.force_login(self.user)
        resp = self.client.get("/api/products/?deur=ophalen&bestelling=%C2%B2")
        self.assertEqual(resp.status_code, 200)
