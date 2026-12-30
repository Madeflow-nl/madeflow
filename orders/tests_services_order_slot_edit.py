"""Een afgebroken tijdswijziging laat de opgeslagen order ongemoeid."""

from datetime import time
from unittest.mock import patch

from orders.services.order_slot_edit import update_pickup_slot
from orders.tests_order_edit_slot import _SlotEditBase


class SlotEditAtomicTests(_SlotEditBase):
    def test_update_pickup_slot_rolt_terug_bij_mislukte_audit(self) -> None:
        before = self.order.pickup_time_start
        with patch("orders.services.audit.log_pickup_slot_changed", side_effect=ValueError("test")):
            with self.assertRaises(ValueError):
                update_pickup_slot(self.order, time(10), tenant=self.tenant)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_time_start, before)
