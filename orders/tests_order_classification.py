"""Tests voor order_classification helpers."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.test import SimpleTestCase
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.order_classification import (
    INACTIVE_STATUSES,
    classify_orders,
    effective_fulfilment_date,
    is_active_for_customer,
)


def _build_order_kwargs(tenant: Any, customer: Any, **overrides: Any) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "tenant": tenant,
        "customer": customer,
        "status": "processing",
        "payment_method": "mollie",
        "total": Decimal("10.00"),
        "total_tax": Decimal("0.83"),
        "fulfilment_type": "pickup",
        "order_date": timezone.now(),
    }
    defaults.update(overrides)
    return defaults


class InactiveStatusesConstantTests(SimpleTestCase):
    """Bevestig dat INACTIVE_STATUSES precies de 4 'eindstatussen' bevat."""

    def test_contains_all_four(self) -> None:
        self.assertEqual(
            INACTIVE_STATUSES,
            frozenset({"completed", "cancelled", "refunded", "failed"}),
        )


class EffectiveFulfilmentDateTests(MadeFlowTestCase):
    """Pickup-leidende fulfilment-datum (akkoord 2026-05-18)."""

    def _create_order(self, **kwargs: Any) -> Order:
        return Order.objects.create(**_build_order_kwargs(self.tenant, self.customer, **kwargs))

    def test_only_pickup_date_returns_pickup(self) -> None:
        order = self._create_order(pickup_date=date(2026, 5, 20), delivery_date=None)
        self.assertEqual(effective_fulfilment_date(order), date(2026, 5, 20))

    def test_only_delivery_date_returns_delivery(self) -> None:
        order = self._create_order(
            fulfilment_type="delivery",
            pickup_date=None,
            delivery_date=date(2026, 5, 22),
        )
        self.assertEqual(effective_fulfilment_date(order), date(2026, 5, 22))

    def test_both_dates_pickup_leidend(self) -> None:
        """Edge: beide datums ingevuld - pickup_date wint."""
        order = self._create_order(
            pickup_date=date(2026, 5, 20),
            delivery_date=date(2026, 5, 22),
        )
        self.assertEqual(effective_fulfilment_date(order), date(2026, 5, 20))

    def test_both_none_returns_none(self) -> None:
        order = self._create_order(pickup_date=None, delivery_date=None)
        self.assertIsNone(effective_fulfilment_date(order))


class IsActiveForCustomerTests(MadeFlowTestCase):
    """Classificatie-regels: status + datum bepalen samen 'actief'."""

    today = date(2026, 5, 18)

    def _create_order(self, **kwargs: Any) -> Order:
        return Order.objects.create(**_build_order_kwargs(self.tenant, self.customer, **kwargs))

    def test_processing_pickup_today_is_active(self) -> None:
        order = self._create_order(status="processing", pickup_date=self.today)
        self.assertTrue(is_active_for_customer(order, self.today))

    def test_processing_pickup_tomorrow_is_active(self) -> None:
        order = self._create_order(status="processing", pickup_date=date(2026, 5, 19))
        self.assertTrue(is_active_for_customer(order, self.today))

    def test_processing_pickup_yesterday_is_past(self) -> None:
        """Datum verleden weegt zelfs bij niet-afgesloten status."""
        order = self._create_order(status="processing", pickup_date=date(2026, 5, 17))
        self.assertFalse(is_active_for_customer(order, self.today))

    def test_pending_no_date_is_past(self) -> None:
        """Misbruikscenario uit spec: zonder datum geen actie mogelijk."""
        order = self._create_order(status="pending", pickup_date=None, delivery_date=None)
        self.assertFalse(is_active_for_customer(order, self.today))

    def test_completed_future_date_is_past(self) -> None:
        """Misbruikscenario uit spec: status weegt boven datum-fluke."""
        order = self._create_order(status="completed", pickup_date=date(2026, 5, 20))
        self.assertFalse(is_active_for_customer(order, self.today))

    def test_cancelled_future_date_is_past(self) -> None:
        order = self._create_order(status="cancelled", pickup_date=date(2026, 5, 20))
        self.assertFalse(is_active_for_customer(order, self.today))

    def test_refunded_future_date_is_past(self) -> None:
        order = self._create_order(status="refunded", pickup_date=date(2026, 5, 20))
        self.assertFalse(is_active_for_customer(order, self.today))

    def test_failed_future_date_is_past(self) -> None:
        order = self._create_order(status="failed", pickup_date=date(2026, 5, 20))
        self.assertFalse(is_active_for_customer(order, self.today))

    def test_delivery_order_tomorrow_is_active(self) -> None:
        order = self._create_order(
            status="processing",
            fulfilment_type="delivery",
            pickup_date=None,
            delivery_date=date(2026, 5, 19),
        )
        self.assertTrue(is_active_for_customer(order, self.today))

    def test_pickup_leidend_with_both_dates(self) -> None:
        """Pickup morgen + delivery gisteren - pickup leidend - active."""
        order = self._create_order(
            status="processing",
            pickup_date=date(2026, 5, 19),
            delivery_date=date(2026, 5, 17),
        )
        self.assertTrue(is_active_for_customer(order, self.today))


class ClassifyOrdersTests(MadeFlowTestCase):
    """Splitsing + sortering van een lijst orders."""

    today = date(2026, 5, 18)

    def _create_order(self, **kwargs: Any) -> Order:
        return Order.objects.create(**_build_order_kwargs(self.tenant, self.customer, **kwargs))

    def test_empty_input(self) -> None:
        active, past = classify_orders([], self.today)
        self.assertEqual(active, [])
        self.assertEqual(past, [])

    def test_mixed_input_correct_split(self) -> None:
        active_order = self._create_order(status="processing", pickup_date=date(2026, 5, 20))
        past_order = self._create_order(status="completed", pickup_date=date(2026, 5, 10))
        active, past = classify_orders([active_order, past_order], self.today)
        self.assertEqual(active, [active_order])
        self.assertEqual(past, [past_order])

    def test_active_sorted_oplopend(self) -> None:
        """Eerstvolgende bovenaan, verder weg eronder."""
        far = self._create_order(status="processing", pickup_date=date(2026, 5, 25))
        near = self._create_order(status="processing", pickup_date=date(2026, 5, 19))
        active, _ = classify_orders([far, near], self.today)
        self.assertEqual(active, [near, far])

    def test_past_sorted_aflopend(self) -> None:
        """Recentste eerdere bestelling bovenaan."""
        old = self._create_order(status="completed", pickup_date=date(2026, 4, 1))
        recent = self._create_order(status="completed", pickup_date=date(2026, 5, 10))
        _, past = classify_orders([old, recent], self.today)
        self.assertEqual(past, [recent, old])

    def test_past_with_no_date_sorted_last(self) -> None:
        """Edge: cancelled order zonder datum staat onderaan past-lijst."""
        no_date = self._create_order(status="cancelled", pickup_date=None, delivery_date=None)
        with_date = self._create_order(status="completed", pickup_date=date(2026, 5, 10))
        _, past = classify_orders([no_date, with_date], self.today)
        self.assertEqual(past[0], with_date)
        self.assertEqual(past[-1], no_date)
