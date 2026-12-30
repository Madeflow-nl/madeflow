"""De presenter bewaart snapshots en leest uitsluitend vooraf geladen relaties."""

from __future__ import annotations

from datetime import time
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.services.order_list_payload import build_order_list_item
from orders.services.slot_display import SlotLookup
from payments.models import Payment


class OrderListPayloadTests(FrozenTimeMixin, MadeFlowTestCase):
    def _loaded_order(self, method: str, paid: bool = False) -> Order:
        location, _ = PickupLocation.objects.get_or_create(tenant=self.tenant, name="Winkel")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=location,
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_time_start=time(9),
            fulfilment_type="pickup",
            status="processing",
            payment_method=method,
            total=Decimal("12.50"),
            is_seen=False,
        )
        if paid:
            Payment.objects.create(order=order, amount=order.total, status="paid")
        loaded: Order = (
            Order.objects.for_tenant(self.tenant)
            .select_related(
                "customer__price_category", "pickup_location", "schedule_link__schedule"
            )
            .prefetch_related("lines", "payments__refunds")
            .get(pk=order.pk)
        )
        return loaded

    def _item(self, order: Order, enabled: bool = False) -> dict[str, Any]:
        assert order.pickup_location_id is not None
        lookup: SlotLookup = {
            (order.pickup_location_id, timezone.localdate().isoweekday(), time(9)): time(10)
        }
        with self.assertNumQueries(0):
            return build_order_list_item(
                order,
                customer_label="Factuurklant",
                lines=[{"name": "Vrije regel"}],
                slot_lookup=lookup,
                slots_enabled=enabled,
                split_position=(2, 3),
                shipping=None,
                custom_text_summary="Gefeliciteerd",
                has_custom_text=True,
            )

    def test_loaded_row_preserves_labels_and_split_context_without_queries(self) -> None:
        order = self._loaded_order("cod")
        item = self._item(order)
        self.assertEqual(item["customer_name"], "Factuurklant")
        self.assertEqual(item["lines"], [{"name": "Vrije regel"}])
        self.assertEqual((item["split_index"], item["split_total"]), (2, 3))
        self.assertEqual(item["custom_text_summary"], "Gefeliciteerd")
        self.assertEqual(item["total"], "12.50")
        self.assertEqual(item["openstaand_saldo"], "12.50")
        self.assertFalse(item["is_seen"])
        order.refresh_from_db()
        self.assertFalse(order.is_seen)

    def test_payment_badges_keep_paid_account_and_unpaid_distinct(self) -> None:
        for method, paid, label, outstanding in (
            ("cod", False, "Nog te betalen", "12,50"),
            ("on_account", False, "Op rekening", ""),
            ("bitcoin", True, "Betaald", ""),
        ):
            with self.subTest(method=method):
                item = self._item(self._loaded_order(method, paid))
                self.assertEqual(item["payment_paid"], paid)
                self.assertEqual(item["payment_label"], label)
                self.assertEqual(item["payment_outstanding"], outstanding)

    def test_disabled_slots_hide_historical_start_and_enabled_slots_show_lookup(self) -> None:
        order = self._loaded_order("cod")
        self.assertEqual(self._item(order)["pickup_time"], "")
        self.assertEqual(self._item(order, enabled=True)["pickup_time"], "09:00\u201310:00")

    def test_delivery_keeps_legacy_pickup_keys_with_delivery_date(self) -> None:
        order = self._loaded_order("cod")
        order.fulfilment_type = "delivery"
        order.delivery_date = timezone.localdate()
        order.pickup_date = None
        item = self._item(order)
        self.assertEqual(item["pickup_date"], order.delivery_date.isoformat())
        self.assertEqual(item["fulfilment_type"], "delivery")
