"""Gedeelde opzet voor de taaltests van de herhalingen (onderdeel 04, vaste bestellingen)."""

from __future__ import annotations

from datetime import date, timedelta

from core.test_base import FrozenTimeMixin
from customers.models import Customer
from orders.tests_language_hulp import BestellingTaalTestCase
from products.models import Product
from recurring_orders.models import OrderSchedule
from recurring_orders.tests_closure_skip import (
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)

VANDAAG = date(2026, 5, 6)


class HerhalingTaalTestCase(FrozenTimeMixin, BestellingTaalTestCase):
    """Tenant met vier talen en één lopende vaste bestelling voor 'Proefklant Herhaling'."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Proefklant Herhaling"
        self.customer.save(update_fields=["name"])
        self.product: Product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.locatie = _make_pickup_location(self.tenant, name="Winkel Hoofdstraat")
        self.schedule = self.maak_schedule(self.customer)

    def maak_schedule(self, klant: Customer) -> OrderSchedule:
        bron = _make_template_order(self.tenant, klant, self.product, self.locatie)
        return _make_schedule(self.tenant, klant, bron, next_run=VANDAAG + timedelta(days=3))
