"""Split-order capaciteit-telling met tijdsblokken (COMMIT_10).

Children erven de afhaaltijd van de parent NIET (blijven None), zodat de groep maar
één keer in de capaciteit drukt. Maar er is geen structurele uitsluiting: geeft de
bakker een child later bewust een eigen blok (edit-flow COMMIT_8), dan telt dat
child wel mee.
"""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation, PickupSlot
from orders.services.order_split import OrderSplitService
from orders.services.slot_capacity import count_slot_usage
from products.models import Product

# Eerstvolgende maandag strikt in de toekomst (zie tests_order_edit_slot): voorkomt
# datum-rot van een hardcoded pickup-datum.
_today = timezone.localdate()
MONDAY = _today + timedelta(days=(8 - _today.isoweekday()) % 7 or 7)


class SplitOrderSlotTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij",
            type="shop",
            time_slots_enabled=True,
            is_active=True,
        )
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(10, 0),
            end_time=time(11, 0),
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="BR-1", is_active=True, vat_category=self.vat_laag
        )
        self.parent = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=MONDAY,
            pickup_location=self.location,
            pickup_time_start=time(10, 0),
            total=Decimal("20.00"),
            total_tax=Decimal("0.00"),
            payment_method="mollie",
        )
        self.line = OrderLine.objects.create(
            order=self.parent,
            product=self.product,
            quantity=4,
            unit_price=Decimal("5.00"),
            total_price=Decimal("20.00"),
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0.0900"),
        )

    def _split(self) -> list[Order]:
        result = OrderSplitService().execute_split(
            order=self.parent,
            child_count=2,
            allocations={self.line.id: {"1": 2, "2": 2}},
            child_pickup_dates={"1": MONDAY.isoformat(), "2": MONDAY.isoformat()},
            actor=self.user,
        )
        assert result["split_ok"], f"Split faalde: {result}"
        self.parent.refresh_from_db()
        return list(Order.objects.filter(split_parent=self.parent).order_by("pk"))

    def test_children_have_no_slot(self) -> None:
        children = self._split()
        self.assertEqual(len(children), 2)
        for child in children:
            self.assertIsNone(child.pickup_time_start)
            self.assertEqual(child.pickup_date, MONDAY)  # datum erft wel

    def test_capacity_counts_parent_once(self) -> None:
        self._split()
        # Parent (1 slot) + 2 children (None) -> 1, niet 3.
        self.assertEqual(count_slot_usage(self.tenant, self.location, MONDAY, time(10, 0)), 1)

    def test_baker_assigned_child_counts(self) -> None:
        """Geen structurele uitsluiting: een child met een door de bakker gegeven
        blok telt wel mee (besluit 1)."""
        children = self._split()
        children[0].pickup_time_start = time(10, 0)
        children[0].save(update_fields=["pickup_time_start"])
        self.assertEqual(count_slot_usage(self.tenant, self.location, MONDAY, time(10, 0)), 2)
