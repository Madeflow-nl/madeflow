"""Tests voor account_orders_overview service."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.services.account_orders_overview import (
    AccountOrdersOverview,
    OrderCardData,
    build_for_customer,
)


def _build_order_kwargs(tenant: Any, customer: Customer, **overrides: Any) -> dict[str, Any]:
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


class BuildForCustomerStructureTests(MadeFlowTestCase):
    """Verifieer dat de overview de juiste shape en velden teruggeeft."""

    today = date(2026, 5, 18)

    def setUp(self) -> None:
        super().setUp()
        self.pickup_location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij centrum",
            is_active=True,
        )

    def _create_order(self, **kwargs: Any) -> Order:
        return Order.objects.create(**_build_order_kwargs(self.tenant, self.customer, **kwargs))

    def test_empty_customer_returns_empty_overview(self) -> None:
        overview = build_for_customer(self.customer, self.tenant, self.today, {})
        self.assertIsInstance(overview, AccountOrdersOverview)
        self.assertEqual(overview.active, [])
        self.assertEqual(overview.past, [])
        self.assertEqual(overview.past_total_count, 0)
        self.assertEqual(overview.past_initial_limit, 5)

    def test_active_and_past_correct_split(self) -> None:
        active_order = self._create_order(
            status="processing",
            pickup_date=date(2026, 5, 20),
            pickup_location=self.pickup_location,
        )
        past_order = self._create_order(
            status="completed",
            pickup_date=date(2026, 5, 10),
            pickup_location=self.pickup_location,
        )
        overview = build_for_customer(self.customer, self.tenant, self.today, {})

        self.assertEqual(len(overview.active), 1)
        self.assertEqual(len(overview.past), 1)
        self.assertEqual(overview.active[0].order, active_order)
        self.assertEqual(overview.past[0].order, past_order)
        self.assertEqual(overview.past_total_count, 1)

    def test_card_data_has_required_fields(self) -> None:
        self._create_order(
            status="processing",
            pickup_date=date(2026, 5, 20),
            pickup_location=self.pickup_location,
        )
        overview = build_for_customer(self.customer, self.tenant, self.today, {})
        card = overview.active[0]
        self.assertIsInstance(card, OrderCardData)
        self.assertEqual(card.effective_date, date(2026, 5, 20))
        self.assertIn(card.relative_label, {"vandaag", "morgen", "over 2 dagen"})
        self.assertEqual(card.location_label, "Afhaalpunt:")
        self.assertEqual(card.location_value, "Bakkerij centrum")
        self.assertFalse(card.is_past)
        self.assertEqual(card.past_line, "")


class LocationResolutionTests(MadeFlowTestCase):
    """Test location_label + location_value per fulfilment_type en business-status."""

    today = date(2026, 5, 18)

    def setUp(self) -> None:
        super().setUp()
        self.pickup_location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij centrum",
            is_active=True,
        )

    def _create_order(self, **kwargs: Any) -> Order:
        return Order.objects.create(**_build_order_kwargs(self.tenant, self.customer, **kwargs))

    def test_pickup_order_uses_location_name(self) -> None:
        self._create_order(
            status="processing",
            pickup_date=date(2026, 5, 20),
            pickup_location=self.pickup_location,
        )
        overview = build_for_customer(self.customer, self.tenant, self.today, {})
        card = overview.active[0]
        self.assertEqual(card.location_label, "Afhaalpunt:")
        self.assertEqual(card.location_value, "Bakkerij centrum")

    def test_pickup_order_without_location_falls_back_to_unknown(self) -> None:
        self._create_order(
            status="processing",
            pickup_date=date(2026, 5, 20),
            pickup_location=None,
        )
        overview = build_for_customer(self.customer, self.tenant, self.today, {})
        card = overview.active[0]
        self.assertEqual(card.location_value, "(onbekend)")

    def test_delivery_order_uses_shipping_address(self) -> None:
        self._create_order(
            status="processing",
            fulfilment_type="delivery",
            pickup_date=None,
            delivery_date=date(2026, 5, 20),
            shipping_address_1="Lindelaan 8",
            shipping_postcode="1217 EG",
            shipping_city="Hilversum",
        )
        overview = build_for_customer(self.customer, self.tenant, self.today, {})
        card = overview.active[0]
        self.assertEqual(card.location_label, "Bezorgadres:")
        self.assertEqual(card.location_value, "Lindelaan 8, 1217 EG Hilversum")

    def test_wholesale_delivery_prepends_company_name(self) -> None:
        wholesale_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Restaurant De Smaak",
            email="restaurant@example.com",
            company_name="Restaurant De Smaak",
        )
        Order.objects.create(
            **_build_order_kwargs(
                self.tenant,
                wholesale_customer,
                status="processing",
                fulfilment_type="delivery",
                pickup_date=None,
                delivery_date=date(2026, 5, 20),
                shipping_address_1="Marktplein 5",
                shipping_postcode="1234 CD",
                shipping_city="Utrecht",
            )
        )
        overview = build_for_customer(wholesale_customer, self.tenant, self.today, {})
        card = overview.active[0]
        self.assertEqual(card.location_label, "Bezorgadres:")
        self.assertTrue(card.location_value.startswith("Restaurant De Smaak"))
        self.assertIn("Marktplein 5", card.location_value)
        self.assertIn("1234 CD Utrecht", card.location_value)


class PastVerbTests(MadeFlowTestCase):
    """Werkwoord-mapping voor eerdere-cards op basis van status + fulfilment."""

    today = date(2026, 5, 18)

    def _create_order(self, **kwargs: Any) -> Order:
        return Order.objects.create(**_build_order_kwargs(self.tenant, self.customer, **kwargs))

    def test_completed_pickup_returns_afgehaald(self) -> None:
        self._create_order(status="completed", pickup_date=date(2026, 5, 10))
        overview = build_for_customer(self.customer, self.tenant, self.today, {})
        self.assertEqual(overview.past[0].past_line, "Afgehaald op 10 mei 2026")

    def test_completed_delivery_returns_bezorgd(self) -> None:
        self._create_order(
            status="completed",
            fulfilment_type="delivery",
            pickup_date=None,
            delivery_date=date(2026, 5, 10),
        )
        overview = build_for_customer(self.customer, self.tenant, self.today, {})
        self.assertEqual(overview.past[0].past_line, "Bezorgd op 10 mei 2026")

    def test_cancelled_returns_geannuleerd(self) -> None:
        self._create_order(status="cancelled", pickup_date=date(2026, 5, 10))
        overview = build_for_customer(self.customer, self.tenant, self.today, {})
        self.assertEqual(overview.past[0].past_line, "Geannuleerd op 10 mei 2026")

    def test_failed_returns_geannuleerd(self) -> None:
        self._create_order(status="failed", pickup_date=date(2026, 5, 10))
        overview = build_for_customer(self.customer, self.tenant, self.today, {})
        self.assertEqual(overview.past[0].past_line, "Geannuleerd op 10 mei 2026")


class IsEditableTests(MadeFlowTestCase):
    """Active orders krijgen is_editable via levering_te_wijzigen; past altijd False."""

    today = date(2026, 5, 18)

    def _create_order(self, **kwargs: Any) -> Any:
        return Order.objects.create(**_build_order_kwargs(self.tenant, self.customer, **kwargs))

    @patch("orders.services.account_orders_overview.levering_te_wijzigen")
    def test_active_order_calls_can_edit(self, mock_can_edit: Any) -> None:
        mock_can_edit.return_value = True
        self._create_order(status="processing", pickup_date=date(2026, 5, 20))
        overview = build_for_customer(self.customer, self.tenant, self.today, {})
        self.assertTrue(overview.active[0].is_editable)
        self.assertTrue(mock_can_edit.called)

    @patch("orders.services.account_orders_overview.levering_te_wijzigen")
    def test_active_order_can_edit_false_propagates(self, mock_can_edit: Any) -> None:
        mock_can_edit.return_value = False
        self._create_order(status="processing", pickup_date=date(2026, 5, 20))
        overview = build_for_customer(self.customer, self.tenant, self.today, {})
        self.assertFalse(overview.active[0].is_editable)

    @patch("orders.services.account_orders_overview.levering_te_wijzigen")
    def test_past_order_is_never_editable(self, mock_can_edit: Any) -> None:
        mock_can_edit.return_value = True  # zou misleiden als het aangeroepen werd
        self._create_order(status="completed", pickup_date=date(2026, 5, 10))
        overview = build_for_customer(self.customer, self.tenant, self.today, {})
        self.assertFalse(overview.past[0].is_editable)
