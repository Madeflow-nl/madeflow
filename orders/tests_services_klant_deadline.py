"""Eén wijzig-deadline voor de klant (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_03).

De grens is `levering.wijzigen_tot_voor`: de strengste van bakkerij en klant op de
afhaal- of bezorgdag. order_edit, Mijn bestellingen, het verzet-signaal en de
klant-API houden zich er alle vier aan. FIXED_NOW woensdag 6 mei 2026 12:00,
bakkerij-cutoff 18:00 met 1 dag.
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from core.models.audit_log import ActorType
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from orders.services.klant_deadline import ensure_klant_deadline
from orders.services.order_edit import (
    OrderEditNotAllowed,
    update_pickup_date,
    update_pickup_location,
)
from products.models import Product, ProductPrice


class _DeadlineBase(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1"
        )
        self.other_location = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt", address="Plein 1"
        )
        self.klant_user = User.objects.create_user(username="klant@deadline.example", password="pw")
        CustomerAccount.objects.create(
            user=self.klant_user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=100,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )

    def _order(self, customer: Customer | None = None, **extra: Any) -> Order:
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": customer or self.customer,
            "status": "processing",
            "payment_method": "on_account",
            "order_date": timezone.now(),
            "total": Decimal("7.00"),
            "fulfilment_type": "pickup",
            "pickup_date": date(2026, 5, 9),
            "pickup_location": self.location,
        }
        velden.update(extra)
        order = Order.objects.create(**velden)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("3.50"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.58"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _bezorging(self, dag: date) -> Order:
        return self._order(
            fulfilment_type="delivery", pickup_date=None, delivery_date=dag, pickup_location=None
        )

    def _langere_besteltijd(self) -> None:
        """Klant-cutoff 3 dagen: voor afhaal za 9 mei is de grens wo 6 mei 18:00."""
        self.price_category.order_cutoff_days = 3
        self.price_category.save(update_fields=["order_cutoff_days"])
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])


class EnsureKlantDeadlineTests(_DeadlineBase):
    def test_voor_de_deadline_mag_het(self) -> None:
        ensure_klant_deadline(self._order())

    def test_bezorging_na_de_deadline_weigert(self) -> None:
        with self.assertRaises(OrderEditNotAllowed) as ctx:
            ensure_klant_deadline(self._bezorging(date(2026, 5, 6)))
        self.assertIn("Wijzigen kon tot di 5 mei 18:00", str(ctx.exception))

    def test_klant_met_langere_besteltijd_weigert_eerder(self) -> None:
        self._langere_besteltijd()
        order = self._order(pickup_date=date(2026, 5, 8))
        with self.assertRaises(OrderEditNotAllowed):
            ensure_klant_deadline(order)

    def test_zonder_cutoff_tijd_geen_grens(self) -> None:
        self.tenant.cutoff_time = None
        self.tenant.save(update_fields=["cutoff_time"])
        ensure_klant_deadline(self._bezorging(date(2026, 5, 6)))


class ServiceVangnetTests(_DeadlineBase):
    """Achter de deur: de klant-acties op datum en locatie weigeren zelf ook."""

    def test_datum_verzetten_door_klant_na_deadline_weigert(self) -> None:
        order = self._bezorging(date(2026, 5, 6))
        with self.assertRaises(OrderEditNotAllowed):
            update_pickup_date(order, date(2026, 5, 14), self.tenant, actor_type=ActorType.CUSTOMER)
        order.refresh_from_db()
        self.assertEqual(order.delivery_date, date(2026, 5, 6))

    def test_locatie_door_klant_na_klantgrens_weigert(self) -> None:
        self._langere_besteltijd()
        order = self._order(pickup_date=date(2026, 5, 8))
        with self.assertRaises(OrderEditNotAllowed):
            update_pickup_location(
                order, self.other_location, self.tenant, actor_type=ActorType.CUSTOMER
            )

    def test_bakker_houdt_eigen_regels(self) -> None:
        self._langere_besteltijd()
        order = self._order(pickup_date=date(2026, 5, 8))
        self.assertTrue(
            update_pickup_location(
                order, self.other_location, self.tenant, actor_type=ActorType.STAFF
            )
        )


class ApiDeurTests(_DeadlineBase):
    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.klant_user)

    def _post(self, naam: str, order: Order, data: dict[str, Any]) -> Any:
        return self.api.post(
            reverse(f"api:order-edit-{naam}", args=[order.id]), data, format="json"
        )

    def test_bezorging_na_deadline_regels_geweigerd(self) -> None:
        order = self._bezorging(date(2026, 5, 6))
        response = self._post(
            "update-lines", order, {"lines": [{"product_id": self.product.id, "quantity": 5}]}
        )
        self.assertEqual(response.status_code, 409)
        self.assertIn("ligt vast", response.json()["detail"])
        self.assertEqual(order.lines.get().quantity, 2)

    def test_bezorging_na_deadline_datum_geweigerd(self) -> None:
        order = self._bezorging(date(2026, 5, 6))
        response = self._post("update-pickup-date", order, {"pickup_date": "2026-05-14"})
        self.assertEqual(response.status_code, 409)

    def test_klant_met_langere_besteltijd_locatie_geweigerd(self) -> None:
        self._langere_besteltijd()
        order = self._order(pickup_date=date(2026, 5, 8))
        response = self._post(
            "update-location", order, {"pickup_location_id": self.other_location.id}
        )
        self.assertEqual(response.status_code, 409)
        order.refresh_from_db()
        self.assertEqual(order.pickup_location_id, self.location.id)

    def test_afhaal_voor_deadline_ongewijzigd(self) -> None:
        order = self._order()
        response = self._post(
            "update-lines", order, {"lines": [{"product_id": self.product.id, "quantity": 3}]}
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(order.lines.get().quantity, 3)

    def test_order_van_andere_klant_onbereikbaar(self) -> None:
        andere = Customer.objects.create(tenant=self.tenant, name="Ander", email="a@b.nl")
        order = self._order(customer=andere)
        response = self._post(
            "update-lines", order, {"lines": [{"product_id": self.product.id, "quantity": 9}]}
        )
        self.assertIn(response.status_code, (403, 404))
        self.assertEqual(order.lines.get().quantity, 2)


@override_settings(ROOT_URLCONF="shop.urls")
class PaginaTests(_DeadlineBase):
    """Mijn bestellingen biedt nergens wijzigen aan waar de klantgrens voorbij is."""

    def setUp(self) -> None:
        super().setUp()
        self._langere_besteltijd()
        self.order = self._order(pickup_date=date(2026, 5, 8))
        self.web = Client()
        self.web.force_login(self.klant_user)

    def test_bestellingen_toont_geen_wijzigen(self) -> None:
        response = self.web.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Bekijken / wijzigen")
        self.assertContains(response, "Ligt vast")

    def test_order_edit_staat_op_ligt_vast(self) -> None:
        response = self.web.get(f"/account/bestellingen/{self.order.id}/wijzig/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["beyond_cutoff"])
        self.assertFalse(response.context["editable"])
        self.assertContains(response, "Wijzigen kon tot di 5 mei 18:00.")
