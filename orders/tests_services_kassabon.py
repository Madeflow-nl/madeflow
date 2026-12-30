"""``is_kassabon``: welke counter-orders krijgen geen geannuleerd-/mislukt-mail.

Zie ``docs/features/kassa-upsell-gefactureerd.md`` en de mailtests in
``kassa/tests_losse_bon_betaalpaden.py``.
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderCreatedVia
from orders.services.order_creation_flow import is_kassabon


class IsKassabonTests(MadeFlowTestCase):
    def _order(self, fulfilment_type: str, created_via: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type=fulfilment_type,
            created_via=created_via,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("3.50"),
        )

    def test_counter_uit_de_kassa(self) -> None:
        self.assertTrue(is_kassabon(self._order("counter", OrderCreatedVia.KASSA)))

    def test_counter_via_webshop_niet(self) -> None:
        self.assertFalse(is_kassabon(self._order("counter", OrderCreatedVia.WEBSHOP)))

    def test_afhaal_uit_de_kassa_niet(self) -> None:
        self.assertFalse(is_kassabon(self._order("pickup", OrderCreatedVia.KASSA)))
