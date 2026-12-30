"""Tests voor het tijdsblok in de bevestigingsmails (COMMIT_9).

Het tijdsblok zit in de gedeelde pickup-block-context (`_get_pickup_context`), dus
beide order-confirmation-routes (notifications + accounts) en de datum-gewijzigd-
mail krijgen het automatisch. De context levert de hele zin "Tussen 10:00 en 11:00"
(73T003); een order zonder slot toont de regel niet.
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from django.template.loader import render_to_string
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications.context import (
    build_order_confirmation_context,
    build_order_on_account_context,
    build_pickup_date_changed_context,
)
from orders.models import Order, PickupLocation, PickupSlot

MONDAY = date(2026, 6, 8)  # isoweekday 1


class EmailSlotContextTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True, is_active=True
        )
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(10, 0),
            end_time=time(11, 0),
        )

    def _order(self, *, pickup_time_start: time | None = time(10, 0)) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            pickup_date=MONDAY,
            pickup_location=self.location,
            pickup_time_start=pickup_time_start,
        )

    def _delivery_order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            fulfilment_type="delivery",
            delivery_date=MONDAY,
        )

    # --- notifications-route (hoofd-bevestiging) ---

    def test_confirmation_context_has_window(self) -> None:
        ctx = build_order_confirmation_context(self._order())
        self.assertEqual(ctx["pickup_time_window"], "Tussen 10:00 en 11:00")

    def test_confirmation_context_no_window_without_slot(self) -> None:
        ctx = build_order_confirmation_context(self._order(pickup_time_start=None))
        self.assertEqual(ctx["pickup_time_window"], "")

    def test_delivery_has_no_window(self) -> None:
        ctx = build_order_confirmation_context(self._delivery_order())
        self.assertFalse(ctx.get("pickup_time_window"))

    # --- accounts-route (op rekening) ---

    def test_on_account_context_has_window(self) -> None:
        ctx = build_order_on_account_context(self._order())
        self.assertEqual(ctx["pickup_time_window"], "Tussen 10:00 en 11:00")

    # --- datum-gewijzigd-mail (COMMIT_8 uitgesteld, hier mee) ---

    def test_pickup_date_changed_context_has_window(self) -> None:
        ctx = build_pickup_date_changed_context(self._order(), old_date=MONDAY)
        self.assertEqual(ctx["pickup_time_window"], "Tussen 10:00 en 11:00")

    def test_date_changed_context_delivery_uses_bezorg_wording(self) -> None:
        """Bezorg-order: subject/preheader zeggen bezorgdatum, datum uit delivery_date."""
        ctx = build_pickup_date_changed_context(self._delivery_order(), old_date=MONDAY)
        self.assertEqual(ctx["subject"], "Je bezorgdatum is gewijzigd")
        self.assertTrue(ctx["is_delivery"])
        self.assertIn("bezorgdatum", ctx["preheader"])
        self.assertIn("8 juni", ctx["nieuwe_datum"])  # delivery_date = MONDAY

    # --- gerenderde mail-template ---

    def test_pickup_block_renders_sentence(self) -> None:
        html = render_to_string(
            "emails/components/_pickup_block.html",
            {"pickup_date": "8 juni 2026", "pickup_time_window": "Tussen 10:00 en 11:00"},
        )
        self.assertIn("Tussen 10:00 en 11:00", html)

    def test_pickup_block_no_line_without_window(self) -> None:
        html = render_to_string(
            "emails/components/_pickup_block.html",
            {"pickup_date": "8 juni 2026", "pickup_time_window": ""},
        )
        self.assertNotIn("Tussen", html)
