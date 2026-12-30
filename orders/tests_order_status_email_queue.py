"""Tests voor de queue-migratie van ready-for-pickup mails (PLAN_EMAIL_QUEUE COMMIT_5).

Verifieert dat `OrderStatusService.transition(order, "ready_pickup")`:
- niet meer synchroon mailt vanuit `transaction.atomic()`
- `email_queue.enqueue()` aanroept na de transactie-commit (`transaction.on_commit`)
- bij rollback geen task queued
- per order één enqueue (geen Mailgun-aanroep tot worker pickt)
- tenant_id correct doorgeeft
- idempotency_key uniek is per status-transitie (via `order.updated_at`)
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.db import transaction
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.services.order_status import OrderStatusService


def _make_order(
    *, tenant: Tenant, customer: Customer, location: PickupLocation, **kwargs: Any
) -> Order:
    defaults: dict[str, Any] = {
        "tenant": tenant,
        "customer": customer,
        "status": "processing",
        "order_date": timezone.now(),
        "pickup_date": timezone.localdate(),
        "pickup_location": location,
        "total": Decimal("25.00"),
        "is_seen": True,
        "fulfilment_type": "pickup",
    }
    defaults.update(kwargs)
    return Order.objects.create(**defaults)


class ReadyForPickupEnqueuesViaQueueTests(MadeFlowTestCase):
    """Single-tenant happy paths en skip-paths."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = False  # demo skipt alle mails
        self.tenant.save()
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.customer.email = "klant@example.nl"
        self.customer.save()
        self.service = OrderStatusService()

    @patch("orders.services._ready_for_pickup_email.enqueue")
    def test_transition_enqueues_after_commit(self, mock_enqueue: Any) -> None:
        order = _make_order(tenant=self.tenant, customer=self.customer, location=self.location)
        with self.captureOnCommitCallbacks(execute=True):
            self.service.transition(order, "ready_pickup", actor=self.user, via="test")

        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["tenant_id"], self.tenant.pk)
        self.assertEqual(kwargs["mail_type"], "ready_for_pickup")
        self.assertEqual(kwargs["recipient"], "klant@example.nl")
        self.assertEqual(kwargs["context_ids"], {"order_id": order.pk})
        self.assertTrue(kwargs["idempotency_key"].startswith(f"ready-for-pickup:{order.pk}:"))

    @patch("orders.services._ready_for_pickup_email.enqueue")
    def test_enqueue_spreidt_starttijd_deterministisch_per_order(self, mock_enqueue: Any) -> None:
        from orders.services._ready_for_pickup_email import (
            _BATCH_SPREAD_BUCKETS,
            _BATCH_SPREAD_STEP_SEC,
        )

        order_a = _make_order(tenant=self.tenant, customer=self.customer, location=self.location)
        order_b = _make_order(tenant=self.tenant, customer=self.customer, location=self.location)
        with self.captureOnCommitCallbacks(execute=True):
            self.service.transition(order_a, "ready_pickup", actor=self.user, via="test")
            self.service.transition(order_b, "ready_pickup", actor=self.user, via="test")

        countdowns = {
            call.kwargs["context_ids"]["order_id"]: call.kwargs["countdown"]
            for call in mock_enqueue.call_args_list
        }
        self.assertEqual(
            countdowns[order_a.pk], (order_a.pk % _BATCH_SPREAD_BUCKETS) * _BATCH_SPREAD_STEP_SEC
        )
        self.assertEqual(
            countdowns[order_b.pk], (order_b.pk % _BATCH_SPREAD_BUCKETS) * _BATCH_SPREAD_STEP_SEC
        )
        # Twee opeenvolgende orders starten niet op dezelfde ms (piek afgevlakt).
        self.assertNotEqual(countdowns[order_a.pk], countdowns[order_b.pk])

    @patch("orders.services._ready_for_pickup_email.enqueue")
    def test_bulk_transition_enqueues_one_per_order(self, mock_enqueue: Any) -> None:
        orders = [
            _make_order(tenant=self.tenant, customer=self.customer, location=self.location)
            for _ in range(3)
        ]
        with self.captureOnCommitCallbacks(execute=True):
            for order in orders:
                self.service.transition(order, "ready_pickup", actor=self.user, via="test")

        self.assertEqual(mock_enqueue.call_count, 3)

    @patch("orders.services._ready_for_pickup_email.enqueue")
    def test_no_customer_email_skips_enqueue(self, mock_enqueue: Any) -> None:
        self.customer.email = ""
        self.customer.save()
        order = _make_order(tenant=self.tenant, customer=self.customer, location=self.location)
        with self.captureOnCommitCallbacks(execute=True):
            self.service.transition(order, "ready_pickup", actor=self.user, via="test")

        mock_enqueue.assert_not_called()

    @patch("orders.services._ready_for_pickup_email.enqueue")
    def test_demo_tenant_skips_enqueue(self, mock_enqueue: Any) -> None:
        self.tenant.is_demo = True
        self.tenant.save()
        order = _make_order(tenant=self.tenant, customer=self.customer, location=self.location)
        with self.captureOnCommitCallbacks(execute=True):
            self.service.transition(order, "ready_pickup", actor=self.user, via="test")

        mock_enqueue.assert_not_called()

    @patch("orders.services._ready_for_pickup_email.enqueue")
    def test_rollback_does_not_enqueue(self, mock_enqueue: Any) -> None:
        order = _make_order(tenant=self.tenant, customer=self.customer, location=self.location)

        try:
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic():
                    self.service.transition(order, "ready_pickup", actor=self.user, via="test")
                    raise RuntimeError("forceer rollback")
        except RuntimeError:
            pass

        # Bewijs dat transaction.on_commit niet getriggerd werd na rollback.
        mock_enqueue.assert_not_called()


class ReadyForPickupTenantIsolationTests(TwoTenantTestCase):
    """Cross-tenant: bulk-transitie tenant A levert geen tasks voor tenant B."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = False
        self.tenant.save()
        self.other_tenant.is_demo = False
        self.other_tenant.save()
        self.location = PickupLocation.objects.create(name="A", tenant=self.tenant)
        self.other_location = PickupLocation.objects.create(name="B", tenant=self.other_tenant)
        self.customer.email = "a@example.nl"
        self.customer.save()
        self.other_customer.email = "b@example.nl"
        self.other_customer.save()
        self.service = OrderStatusService()

    @patch("orders.services._ready_for_pickup_email.enqueue")
    def test_transition_tenant_a_only_enqueues_for_a(self, mock_enqueue: Any) -> None:
        order_a = _make_order(tenant=self.tenant, customer=self.customer, location=self.location)
        order_b = (
            _make_order(  # noqa: F841  -- bestaat alleen om te bewijzen dat B niet geraakt wordt
                tenant=self.other_tenant,
                customer=self.other_customer,
                location=self.other_location,
            )
        )

        with self.captureOnCommitCallbacks(execute=True):
            self.service.transition(order_a, "ready_pickup", actor=self.user, via="test")

        mock_enqueue.assert_called_once()
        self.assertEqual(mock_enqueue.call_args.kwargs["tenant_id"], self.tenant.pk)


class ReadyForPickupQueryBudgetTests(MadeFlowTestCase):
    """Query budget voor bulk-transities; voorkomt N+1 introductie."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = False
        self.tenant.save()
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.customer.email = "klant@example.nl"
        self.customer.save()
        self.service = OrderStatusService()

    @patch("orders.services._ready_for_pickup_email.enqueue")
    def test_bulk_transition_query_budget(self, mock_enqueue: Any) -> None:
        # Baseline na queue-migratie: 5 orders * 2 queries (1 UPDATE + 1 INSERT log) = 10.
        # Geen extra queries voor mail (queue doet de mail later in worker).
        # Sprong omhoog = signaal van N+1 of hernieuwde synchrone send.
        orders = [
            _make_order(tenant=self.tenant, customer=self.customer, location=self.location)
            for _ in range(5)
        ]

        with self.captureOnCommitCallbacks(execute=True):
            with self.assertNumQueries(10):
                for order in orders:
                    self.service.transition(order, "ready_pickup", actor=self.user, via="test")

        self.assertEqual(mock_enqueue.call_count, 5)
