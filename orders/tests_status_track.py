"""Tests voor orders/services/status_track.py.

Verifieert dat build_status_track per order de juiste stages retourneert,
met correcte state, timestamps uit OrderStatusLog, en bij
cancelled/refunded/failed de bereikte stages plus een rode slotstap.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderStatusLog, PickupLocation
from orders.services.status_track import build_status_track


class StatusTrackTestBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop", is_active=True
        )
        self.update_url = "/orders/1/update-status/"

    def _make_order(self, status: str, fulfilment_type: str = "pickup") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=timezone.now(),
            pickup_date=date.today() + timedelta(days=1),
            pickup_location=self.location,
            total=Decimal("10.00"),
            payment_method="cod",
            fulfilment_type=fulfilment_type,
        )


class StatusTrackHappyPathTests(StatusTrackTestBase):
    def test_pending_returns_four_stages_first_current(self) -> None:
        order = self._make_order("pending")
        track = build_status_track(order, self.update_url)
        self.assertEqual(len(track), 4)
        self.assertEqual(track[0]["value"], "pending")
        self.assertEqual(track[0]["state"], "current")
        self.assertEqual(track[1]["value"], "processing")
        self.assertEqual(track[1]["state"], "upcoming")
        # Sequentieel: alleen processing is upcoming; ready en completed disabled.
        self.assertEqual(track[2]["state"], "disabled")
        self.assertEqual(track[3]["state"], "disabled")

    def test_processing_completed_is_disabled_not_upcoming(self) -> None:
        """Sequentieel: vanaf processing is alleen ready (idx 2) upcoming,
        niet completed (idx 3). Skipping vereist 'Andere status' link."""
        order = self._make_order("processing", fulfilment_type="pickup")
        track = build_status_track(order, self.update_url)
        # ready_pickup (idx 2) = upcoming, completed (idx 3) = disabled
        self.assertEqual(track[2]["state"], "upcoming")
        self.assertEqual(track[3]["state"], "disabled")
        self.assertIsNone(track[3]["transition_action_url"])

    def test_processing_pickup_shows_ready_pickup(self) -> None:
        order = self._make_order("processing", fulfilment_type="pickup")
        track = build_status_track(order, self.update_url)
        self.assertEqual(track[2]["value"], "ready_pickup")
        self.assertEqual(track[2]["label"], "Klaar voor afhaal")
        self.assertEqual(track[2]["state"], "upcoming")
        self.assertEqual(track[0]["state"], "done")
        self.assertEqual(track[1]["state"], "current")

    def test_processing_delivery_shows_ready_shipping(self) -> None:
        order = self._make_order("processing", fulfilment_type="delivery")
        track = build_status_track(order, self.update_url)
        self.assertEqual(track[2]["value"], "ready_shipping")
        self.assertEqual(track[2]["label"], "Klaar voor verzending")

    def test_ready_pickup_completed_is_next_upcoming(self) -> None:
        order = self._make_order("ready_pickup")
        track = build_status_track(order, self.update_url)
        self.assertEqual(track[2]["state"], "current")
        self.assertEqual(track[3]["state"], "upcoming")
        self.assertEqual(track[3]["transition_action_url"], self.update_url)

    def test_completed_all_done_no_upcoming(self) -> None:
        order = self._make_order("completed")
        track = build_status_track(order, self.update_url)
        # Alle 4 stages "done" inclusief de laatste (completed): de track is
        # volbracht, dus visueel groen overal (geen accent-current op laatste).
        self.assertEqual(track[0]["state"], "done")
        self.assertEqual(track[1]["state"], "done")
        self.assertEqual(track[2]["state"], "done")
        self.assertEqual(track[3]["state"], "done")
        for step in track:
            self.assertIsNone(
                step["transition_action_url"],
                f"Completed order should have no upcoming transitions; "
                f"step {step['value']} has url {step['transition_action_url']}",
            )


class StatusTrackTerminalRedTests(StatusTrackTestBase):
    """Terminal-states: alleen bereikte stages (uit de log), dan een rode slotstap."""

    def _log(self, order: Order, old: str, new: str, reason: str = "") -> OrderStatusLog:
        return OrderStatusLog.objects.create(
            order=order, old_status=old, new_status=new, via="system", reason=reason
        )

    def test_cancelled_unpaid_shows_only_pending_then_red(self) -> None:
        """KRS-2026-2351: nooit betaald, dus "In behandeling" mag niet groen."""
        order = self._make_order("cancelled")
        self._log(order, "", "pending")
        cancel = self._log(
            order, "pending", "cancelled", "Automatisch geannuleerd na 3 dagen zonder betaling"
        )
        track = build_status_track(order, self.update_url)
        self.assertEqual([s["value"] for s in track], ["pending", "cancelled"])
        self.assertEqual(track[0]["state"], "done")
        self.assertFalse(track[0]["is_terminal_red"])
        red = track[1]
        self.assertTrue(red["is_terminal_red"])
        self.assertEqual(red["label"], "Geannuleerd")
        self.assertEqual(red["timestamp"], cancel.created_at)
        self.assertEqual(red["reason"], "Automatisch geannuleerd na 3 dagen zonder betaling")
        self.assertIsNone(red["transition_action_url"])

    def test_cancelled_after_payment_keeps_processing_done(self) -> None:
        order = self._make_order("cancelled")
        self._log(order, "", "pending")
        self._log(order, "pending", "processing")
        self._log(order, "processing", "cancelled", "Klant geannuleerd")
        track = build_status_track(order, self.update_url)
        self.assertEqual([s["value"] for s in track], ["pending", "processing", "cancelled"])
        self.assertEqual(track[1]["state"], "done")
        self.assertEqual(track[2]["reason"], "Klant geannuleerd")

    def test_cancelled_without_log_does_not_guess_processing(self) -> None:
        order = self._make_order("cancelled")
        track = build_status_track(order, self.update_url)
        self.assertEqual([s["value"] for s in track], ["pending", "cancelled"])
        self.assertEqual(track[1]["reason"], "")
        self.assertIsNone(track[1]["timestamp"])

    def test_failed_shows_pending_then_red(self) -> None:
        order = self._make_order("failed")
        self._log(order, "", "pending")
        self._log(order, "pending", "failed")
        track = build_status_track(order, self.update_url)
        self.assertEqual([s["value"] for s in track], ["pending", "failed"])
        self.assertEqual(track[1]["label"], "Betaling mislukt")
        self.assertTrue(track[1]["is_terminal_red"])

    def test_refunded_from_processing_skips_ready_and_completed(self) -> None:
        order = self._make_order("refunded")
        self._log(order, "", "pending")
        self._log(order, "pending", "processing")
        self._log(order, "processing", "refunded", "Verkeerd")
        track = build_status_track(order, self.update_url)
        self.assertEqual([s["value"] for s in track], ["pending", "processing", "refunded"])
        self.assertEqual(track[2]["label"], "Terugbetaald")

    def test_refunded_without_log_keeps_full_path_done(self) -> None:
        """Refund komt pas na betaling; zonder log blijft de hele track groen."""
        order = self._make_order("refunded")
        track = build_status_track(order, self.update_url)
        self.assertEqual(
            [s["value"] for s in track],
            ["pending", "processing", "ready_pickup", "completed", "refunded"],
        )
        for step in track[:-1]:
            self.assertEqual(step["state"], "done")
        self.assertTrue(track[-1]["is_terminal_red"])


class StatusTrackTimestampTests(StatusTrackTestBase):
    def test_timestamp_from_status_log(self) -> None:
        order = self._make_order("processing")
        log = OrderStatusLog.objects.create(
            order=order,
            old_status="pending",
            new_status="processing",
            via="system",
            reason="test",
        )
        order.refresh_from_db()
        track = build_status_track(order, self.update_url)
        # processing-stap is current; timestamp moet uit log komen
        processing_step = next(s for s in track if s["value"] == "processing")
        self.assertEqual(processing_step["timestamp"], log.created_at)

    def test_no_log_no_timestamp(self) -> None:
        order = self._make_order("pending")
        # geen logs
        track = build_status_track(order, self.update_url)
        for step in track:
            self.assertIsNone(step["timestamp"])


class StatusTrackTerminalRedFlagTests(StatusTrackTestBase):
    """De rode vlag komt nooit op een happy-path-order."""

    def test_no_false_red_flag_in_happy_path(self) -> None:
        order = self._make_order("processing")
        track = build_status_track(order, self.update_url)
        for step in track:
            self.assertFalse(step["is_terminal_red"])

    def test_no_false_red_flag_completed(self) -> None:
        order = self._make_order("completed")
        track = build_status_track(order, self.update_url)
        for step in track:
            self.assertFalse(step["is_terminal_red"])
