"""Tests voor de bewuste cap-override op het create-pad.

``create_order_with_capacity_override`` is de enige plek waar een NIEUWE order
boven de productie-cap mag landen: alleen als de balie er expliciet voor kiest,
en altijd met een spoor in het activity-log (``log_capacity_override``). Zonder
die keuze blijft de muur staan, ook voor callers die de vlag nooit meesturen
(webshop-checkout, herhaalorders).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.services.capacity_error import CapacityError
from orders.services.order_create import (
    OrderLineInput,
    create_order_with_capacity_override,
    log_capacity_override,
)
from products.models import Product, ProductPrice


class CapacityOverrideCreateTests(FrozenTimeMixin, MadeFlowTestCase):
    """Cap-botsing op het create-pad: alleen met expliciete keuze erdoorheen."""

    FIXED_NOW = datetime(2026, 5, 6, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        self.day = self.FIXED_NOW.date() + timedelta(days=2)
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DES-OV",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=3,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.00")
        )

    def _kwargs(self, quantity: int) -> dict[str, Any]:
        return {
            "customer": self.customer,
            "lines": [OrderLineInput(product_id=self.product.pk, quantity=quantity)],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": self.day,
            "pickup_location": self.location,
            "tenant": self.tenant,
        }

    def _logs(self) -> list[ActivityLog]:
        return list(
            ActivityLog.objects.for_tenant(self.tenant).filter(action="capacity_override_used")
        )

    def test_without_override_the_wall_stays(self) -> None:
        """Fail-closed default: geen vlag, geen order, gewoon de CapacityError."""
        with self.assertRaises(CapacityError):
            create_order_with_capacity_override(allow_override=False, **self._kwargs(5))

        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 0)
        self.assertEqual(self._logs(), [])

    def test_override_creates_the_order_above_the_cap(self) -> None:
        """Met de bewuste keuze landt de order alsnog, boven de cap van 3."""
        order, _token = create_order_with_capacity_override(
            allow_override=True, staff_user=self.user, **self._kwargs(5)
        )

        self.assertEqual(order.lines.count(), 1)
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 5)

    def test_override_lands_in_the_activity_log_with_the_numbers(self) -> None:
        """Het log vertelt wie, welk product, hoeveel gevraagd en hoeveel er was."""
        order, _token = create_order_with_capacity_override(
            allow_override=True, staff_user=self.user, **self._kwargs(5)
        )

        logs = self._logs()
        self.assertEqual(len(logs), 1)
        entry = logs[0]
        self.assertEqual(entry.actor, self.user)
        self.assertEqual(entry.target_type, "order")
        self.assertEqual(entry.target_id, order.pk)
        self.assertEqual(
            entry.changes["producten"],
            [
                {
                    "product_id": self.product.pk,
                    "product": "Desembrood",
                    "gevraagd": 5,
                    "beschikbaar": 3,
                    "datum": self.day.isoformat(),
                }
            ],
        )

    def test_no_collision_means_no_log(self) -> None:
        """De vlag alleen is geen overschrijding: binnen de cap wordt niets gelogd."""
        create_order_with_capacity_override(
            allow_override=True, staff_user=self.user, **self._kwargs(2)
        )

        self.assertEqual(self._logs(), [])

    def test_log_capacity_override_is_scoped_to_the_order_tenant(self) -> None:
        """Directe service-call: het log landt op de tenant van de order."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=self.day,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

        log_capacity_override(order, [], actor=self.user)

        logs = self._logs()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].tenant, self.tenant)
        self.assertEqual(logs[0].changes["producten"], [])


class CapacityOverrideDateTests(FrozenTimeMixin, MadeFlowTestCase):
    """Het create-pad kent geen vandaag-carve-out; alleen de override doorbreekt."""

    FIXED_NOW = datetime(2026, 5, 6, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Stol",
            sku="ST-OV",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=1,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.00")
        )

    def _kwargs(self, quantity: int, day: date) -> dict[str, Any]:
        return {
            "customer": self.customer,
            "lines": [OrderLineInput(product_id=self.product.pk, quantity=quantity)],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": day,
            "pickup_location": self.location,
            "tenant": self.tenant,
        }

    def test_a_new_order_for_today_still_needs_the_override(self) -> None:
        """Ook vandaag is een nieuwe order een nieuwe productieclaim."""
        today = self.FIXED_NOW.date()

        with self.assertRaises(CapacityError):
            create_order_with_capacity_override(allow_override=False, **self._kwargs(4, today))

        order, _token = create_order_with_capacity_override(
            allow_override=True, staff_user=self.user, **self._kwargs(4, today)
        )
        self.assertIsNotNone(order.pk)
