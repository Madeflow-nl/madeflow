"""Publiek contract van de coördinator voor gevalideerde baliewijzigingen."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.models.audit_log import ActorType, AuditLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, PickupLocation
from orders.services.order_detail_edit import OrderDetailChanges, apply_order_detail_changes
from orders.services.order_pickup_edit import Unchanged


class OrderDetailEditServiceTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=timezone.localdate() + timedelta(days=7),
            is_seen=False,
        )
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def test_absent_changes_delegate_lock_and_keep_existing_time(self) -> None:
        with patch(
            "orders.services.order_pickup_edit.update_pickup_details", return_value=False
        ) as update:
            result = apply_order_detail_changes(
                self.order, OrderDetailChanges(), tenant=self.tenant, actor_user=self.user
            )
        update.assert_called_once()
        self.assertIs(update.call_args.kwargs["new_slot_start"], Unchanged.TIME)
        self.assertFalse(update.call_args.kwargs["cutoff_exempt"])
        self.assertFalse(result.changed)
        self.assertFalse(result.date_mail_sent)
        self.assertFalse(result.date_mail_suppressed)
        self.assertIsNone(result.error)
        self.order.refresh_from_db()
        self.assertFalse(self.order.is_seen)

    def test_foreign_order_rejected_before_any_query(self) -> None:
        with self.assertNumQueries(0), self.assertRaisesMessage(ValueError, "Order hoort niet"):
            apply_order_detail_changes(
                self.order,
                OrderDetailChanges(pickup_location_id=self.location.pk),
                tenant=self.other_tenant,
                actor_user=self.user,
            )

    def test_location_mail_follows_commit_with_audit_despite_notify_false(self) -> None:
        old_updated_at = timezone.now() - timedelta(days=1)
        Order.objects.filter(pk=self.order.pk).update(updated_at=old_updated_at)
        locations_at_mail = []

        def record(order: Order, *, old_location_name: str) -> None:
            saved = Order.objects.for_tenant(self.tenant).get(pk=order.pk)
            locations_at_mail.append((saved.pickup_location_id, old_location_name))

        with patch(
            "notifications.services.send_pickup_location_changed", side_effect=record
        ) as mail:
            with self.captureOnCommitCallbacks(execute=True):
                result = apply_order_detail_changes(
                    self.order,
                    OrderDetailChanges(pickup_location_id=self.location.pk, notify_customer=False),
                    tenant=self.tenant,
                    actor_user=self.user,
                )
                mail.assert_not_called()
        self.assertTrue(result.changed)
        self.assertIsNone(result.error)
        mail.assert_called_once()
        self.assertEqual(locations_at_mail, [(self.location.pk, "")])
        self.order.refresh_from_db()
        self.assertGreater(self.order.updated_at, old_updated_at)
        log = AuditLog.objects.for_tenant(self.tenant).get(target_id=self.order.pk)
        self.assertEqual(
            (log.action, log.actor_type, log.actor_user_id),
            ("pickup_location_changed", ActorType.STAFF, self.user.pk),
        )
        self.assertTrue(result.location_mail_sent)

    def test_foreign_location_returns_existing_error_without_mail_or_write(self) -> None:
        foreign = PickupLocation.objects.create(tenant=self.other_tenant, name="Anders")
        with patch("notifications.services.send_pickup_location_changed") as mail:
            result = apply_order_detail_changes(
                self.order,
                OrderDetailChanges(pickup_location_id=foreign.pk),
                tenant=self.tenant,
                actor_user=self.user,
            )
        self.assertEqual(result.error, "Ongeldige afhaallocatie.")
        self.assertFalse(result.changed)
        mail.assert_not_called()
        self.order.refresh_from_db()
        self.assertIsNone(self.order.pickup_location_id)

    def test_explicit_empty_slot_delegates_clear_instead_of_keep(self) -> None:
        with patch(
            "orders.services.order_pickup_edit.update_pickup_details", return_value=True
        ) as update:
            result = apply_order_detail_changes(
                self.order,
                OrderDetailChanges(slot_present=True),
                tenant=self.tenant,
                actor_user=self.user,
            )
        self.assertIsNone(update.call_args.kwargs["new_slot_start"])
        self.assertFalse(update.call_args.kwargs["cutoff_exempt"])
        self.assertTrue(result.changed)
