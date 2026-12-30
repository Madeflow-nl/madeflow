"""Contract van status-/betaalpresentatie met geladen orderrelaties."""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from notifications.models import EmailDeliveryLog, FailedOutboundEmail
from orders.models import Order, PickupLocation, PickupSlot, SplitOperationLog
from orders.services.order_detail_context import (
    build_order_detail_status,
    is_status_revert,
    load_order_detail_logs,
    load_order_detail_pickup,
    load_order_detail_split,
)
from orders.views.order_detail_query import order_detail_queryset
from payments.models import Payment, Refund


class OrderDetailStatusContextTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            is_seen=False,
        )

    def test_loaded_status_choices_and_track_cost_no_queries_without_payments(self) -> None:
        order = order_detail_queryset(self.tenant).get(pk=self.order.pk)
        cases: tuple[tuple[str, str, list[str], bool, bool], ...] = (
            (
                "processing",
                "",
                ["ready_pickup", "ready_shipping", "completed", "refunded"],
                True,
                False,
            ),
            ("processing", "post", ["completed", "refunded"], True, False),
            ("ready_pickup", "", ["processing", "completed"], True, True),
            ("ready_shipping", "post", ["processing", "completed"], True, True),
            ("cancelled", "", [], False, False),
        )
        for status, shipping, choices, cancel, revert in cases:
            with self.subTest(status=status, shipping=shipping):
                order.status, order.shipping_method = status, shipping
                with self.assertNumQueries(0):
                    ctx = build_order_detail_status(order, update_status_url="/status/")
                self.assertEqual(ctx["statuses"], choices)
                self.assertEqual(ctx["can_cancel"], cancel)
                self.assertEqual(ctx["can_revert"], revert)
                self.assertIsNone(ctx["paid_payment"])
                self.assertIsNone(ctx["paid_btcpay_payment"])
                self.assertFalse(ctx["refund_state"]["has_paid_payment"])
                self.assertTrue(ctx["status_track"])
        order.status, order.shipping_method = "processing", ""
        track = build_order_detail_status(order, update_status_url="/status/")["status_track"]
        self.assertEqual(
            [step["value"] for step in track],
            ["pending", "processing", "ready_pickup", "completed"],
        )
        self.assertEqual(track[2]["transition_action_url"], "/status/")
        self.order.refresh_from_db()
        self.assertFalse(self.order.is_seen)

    def test_provider_selection_and_refund_amounts_reuse_prefetched_relations(self) -> None:
        mollie = Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("10.00"), mollie_payment_id="tr_test"
        )
        bitcoin = Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("3.00"), btcpay_invoice_id="btc_test"
        )
        Payment.objects.create(
            order=self.order,
            status="failed",
            amount=Decimal("20.00"),
            mollie_payment_id="tr_failed",
        )
        Refund.objects.create(payment=mollie, amount=Decimal("4.00"), status="refunded")
        Refund.objects.create(payment=mollie, amount=Decimal("2.00"), status="pending")
        foreign = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="cancelled",
            order_date=timezone.now(),
            total=Decimal("99.00"),
        )
        Payment.objects.create(
            order=foreign, status="paid", amount=Decimal("99.00"), mollie_payment_id="tr_foreign"
        )
        order = order_detail_queryset(self.tenant).get(pk=self.order.pk)
        order.status = "cancelled"
        with self.assertNumQueries(1):
            ctx = build_order_detail_status(order, update_status_url="/status/")
        self.assertEqual(ctx["paid_payment"], mollie)
        self.assertEqual(ctx["paid_btcpay_payment"], bitcoin)
        refund = ctx["refund_state"]
        self.assertTrue(refund["may_start_refund"])
        self.assertEqual(refund["paid_amount"], Decimal("10.00"))
        self.assertEqual(refund["completed"], Decimal("4.00"))
        self.assertEqual(refund["remaining"], Decimal("6.00"))
        self.assertEqual(refund["pending_amount"], Decimal("2.00"))
        self.assertEqual(refund["retryable_amount"], Decimal("4.00"))

    def test_revert_only_means_ready_to_processing(self) -> None:
        self.assertTrue(is_status_revert("ready_pickup", "processing"))
        self.assertTrue(is_status_revert("ready_shipping", "processing"))
        self.assertFalse(is_status_revert("completed", "processing"))
        self.assertFalse(is_status_revert("ready_pickup", "completed"))

    def test_read_loaders_reject_an_order_from_another_tenant_without_queries(self) -> None:
        for loader in (load_order_detail_logs, load_order_detail_pickup, load_order_detail_split):
            with self.subTest(loader=loader.__name__), self.assertNumQueries(0):
                with self.assertRaisesMessage(ValueError, "Order hoort niet bij deze tenant."):
                    loader(tenant=self.other_tenant, order=self.order)

    def test_log_context_keeps_lazy_split_logs_and_loads_only_relevant_mail(self) -> None:
        logs = []
        for index in range(6):
            log = SplitOperationLog.objects.create(
                parent_order=self.order,
                actor=self.user,
                status="SUCCESS_WITH_WARNINGS" if index == 5 else "FAILED",
            )
            SplitOperationLog.objects.filter(pk=log.pk).update(
                created_at=timezone.now() + timedelta(minutes=index)
            )
            logs.append(log)
        delivered = EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            order_id=self.order.pk,
            event_type="delivered",
            recipient_email=self.customer.email,
            email_type="order_confirmation",
        )
        for key, tenant, resolved, order_id in (
            ("own", self.tenant, None, self.order.pk),
            ("resolved", self.tenant, timezone.now(), self.order.pk),
            ("foreign", self.other_tenant, None, self.order.pk),
            ("another-order", self.tenant, None, self.order.pk + 1000),
        ):
            FailedOutboundEmail.objects.create(
                tenant=tenant,
                mail_type="order_confirmation",
                recipient=self.customer.email,
                context_ids={"order_id": order_id},
                idempotency_key=key,
                failure_reason="Test",
                resolved_at=resolved,
            )
        with self.assertNumQueries(3):
            ctx = load_order_detail_logs(tenant=self.tenant, order=self.order)
        self.assertEqual(ctx["latest_failed_log"], logs[-1])
        self.assertIsNone(ctx["split_logs"]._result_cache)
        with self.assertNumQueries(1):
            loaded = list(ctx["split_logs"])
        self.assertEqual(loaded, list(reversed(logs[1:])))
        with self.assertNumQueries(0):
            self.assertEqual([log.actor for log in loaded], [self.user] * 5)
        self.assertIsInstance(ctx["dead_letter_emails"], list)
        self.assertEqual([m.idempotency_key for m in ctx["dead_letter_emails"]], ["own"])
        self.assertEqual(len(ctx["email_delivery_logs"]), 1)
        self.assertEqual(ctx["email_delivery_logs"][0]["recipient"], delivered.recipient_email)
        self.assertTrue(ctx["email_delivery_logs"][0]["is_delivered"])

    def test_pickup_context_preserves_lazy_locations_slot_selection_and_gates(self) -> None:
        location = PickupLocation.objects.create(tenant=self.tenant, name="A")
        PickupLocation.objects.create(tenant=self.tenant, name="Z")
        PickupLocation.objects.create(tenant=self.tenant, name="Dicht", is_active=False)
        PickupLocation.objects.create(tenant=self.other_tenant, name="Anders")
        self.order.pickup_location = location
        self.order.pickup_date = timezone.localdate()
        self.order.pickup_time_start = time(9)
        self.order.save(update_fields=["pickup_location", "pickup_date", "pickup_time_start"])
        self.tenant.time_slots_enabled = True
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=location,
            weekday=self.order.pickup_date.isoweekday(),
            start_time=time(9),
            end_time=time(10),
        )
        with self.assertNumQueries(2):
            ctx = load_order_detail_pickup(tenant=self.tenant, order=self.order)
        self.assertIsNone(ctx["pickup_locations"]._result_cache)
        with self.assertNumQueries(1):
            self.assertEqual([p.name for p in ctx["pickup_locations"]], ["A", "Z"])
        self.assertEqual(ctx["slot_options"][0]["value"], "09:00")
        self.assertEqual(ctx["slot_options"][0]["usage"], 1)
        self.assertTrue(ctx["slot_options"][0]["is_selected"])
        for fulfilment, enabled in (("delivery", True), ("counter", True), ("pickup", False)):
            self.order.fulfilment_type = fulfilment
            self.tenant.time_slots_enabled = enabled
            with self.subTest(fulfilment=fulfilment, enabled=enabled), self.assertNumQueries(0):
                ctx = load_order_detail_pickup(tenant=self.tenant, order=self.order)
            self.assertEqual(ctx["slot_options"], [])

    def test_split_index_uses_id_order_and_only_same_tenant_children(self) -> None:
        own = []
        for tenant, customer in (
            (self.tenant, self.customer),
            (self.other_tenant, self.other_customer),
            (self.tenant, self.customer),
        ):
            child = Order.objects.create(
                tenant=tenant,
                customer=customer,
                split_parent=self.order,
                order_date=timezone.now(),
                total=Decimal("1.00"),
            )
            if tenant == self.tenant:
                own.append(child)
        loaded = order_detail_queryset(self.tenant).get(pk=own[-1].pk)
        with self.assertNumQueries(1):
            ctx = load_order_detail_split(tenant=self.tenant, order=loaded)
        self.assertEqual(ctx, {"child_split_index": 2, "child_split_total": 2})
        with self.assertNumQueries(0):
            ctx = load_order_detail_split(tenant=self.tenant, order=self.order)
        self.assertEqual(ctx, {"child_split_index": None, "child_split_total": None})
