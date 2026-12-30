"""Regressie: automatisch gegenereerde herhaalorders krijgen GEEN afhaaltijd (COMMIT_10).

De parent/template kan wel een tijd hebben, maar de wekelijks gegenereerde order
komt zonder ``pickup_time_start`` binnen; de bakker plant het blok later via de
edit-flow (COMMIT_8). Vangnet tegen een toekomstige wijziging die de tijd per
ongeluk meekopieert.
"""

from __future__ import annotations

from datetime import time
from unittest.mock import MagicMock, patch

from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from recurring_orders.services import generate_due_order
from recurring_orders.tests_command import (
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)


class RecurringSlotTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        self.template = _make_template_order(
            self.tenant, self.customer, self.product, self.location
        )
        # De template had WEL een afhaaltijd: bewijst dat die niet wordt overgenomen.
        self.template.pickup_time_start = time(10, 0)
        self.template.save(update_fields=["pickup_time_start"])
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.schedule = _make_schedule(
            self.tenant, self.customer, self.template, next_run=timezone.localdate()
        )

    @patch("recurring_orders.services.generate.enqueue")
    def test_generated_order_has_no_slot(self, _mock_enqueue: MagicMock) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(self.schedule)
        assert order is not None
        self.assertIsNone(order.pickup_time_start)
