"""Merkteken intern: een bestelling voor een eigen verkooppunt is geen omzet.

``Order.is_intern`` en ``Order.objects.zonder_intern()`` zijn de twee ingangen
die latere commits gebruiken om interne bestellingen uit omzet, klanten en
facturen te houden, terwijl productie en limieten ze juist wel tellen.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderCreatedVia


class OrderInternTests(MadeFlowTestCase):
    def _order(self, via: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            pickup_date=date(2026, 12, 19),
            fulfilment_type="pickup",
            status="processing",
            total=Decimal("0.00"),
            created_via=via,
        )

    def test_is_intern_volgt_het_merkteken(self) -> None:
        self.assertTrue(self._order(OrderCreatedVia.INTERN).is_intern)
        self.assertFalse(self._order(OrderCreatedVia.STAFF_BACKOFFICE).is_intern)
        self.assertFalse(self._order("").is_intern)

    def test_zonder_intern_laat_alleen_de_interne_weg(self) -> None:
        intern = self._order(OrderCreatedVia.INTERN)
        balie = self._order(OrderCreatedVia.STAFF_BACKOFFICE)
        oud = self._order("")

        rest = set(Order.objects.for_tenant(self.tenant).zonder_intern())

        self.assertNotIn(intern, rest)
        self.assertIn(balie, rest)
        self.assertIn(oud, rest)
