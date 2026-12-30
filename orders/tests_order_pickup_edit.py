"""Gecombineerde wijzigingen, rollback, mail en tenant-isolatie."""

from __future__ import annotations

from datetime import date, time
from unittest.mock import patch

from django.db import transaction

from core.models import AuditLog, Tenant
from orders import tests_services_order_pickup_edit as fixtures
from orders.services.order_edit import update_pickup_date


class PickupDetailsTests(fixtures.PickupDestinationTests):
    def test_delivery_date_does_not_reinterpret_retained_pickup_slot(self) -> None:
        self.order.fulfilment_type = "delivery"
        self.order.delivery_date = self.day
        self.order.save(update_fields=["fulfilment_type", "delivery_date"])
        self.location.open_days = [1]
        self.location.save(update_fields=["open_days"])
        update_pickup_date(self.order, date(2026, 5, 19), self.tenant, send_customer_mail=False)
        self.order.refresh_from_db()
        self.assertEqual(self.order.delivery_date, date(2026, 5, 19))
        self.assertEqual(
            (self.order.pickup_date, self.order.pickup_time_start), (self.day, time(10))
        )

    def test_combined_move_checks_final_destination_only(self) -> None:
        from orders.services.order_pickup_edit import update_pickup_details

        self._occupy(move_date=True)  # Tussenstaat A/18 mei zit vol; einddoel B/18 mei is vrij.
        self.assertTrue(
            update_pickup_details(
                self.order,
                tenant=self.tenant,
                new_date=self.target_day,
                new_location=self.target_location,
                send_customer_mail=False,
            )
        )
        self.order.refresh_from_db()
        self.assertEqual(
            (self.order.pickup_date, self.order.pickup_location),
            (self.target_day, self.target_location),
        )
        self.assertEqual(self.order.pickup_time_start, time(10))

    def test_force_move_with_same_time_is_audited(self) -> None:
        from orders.services.order_pickup_edit import update_pickup_details

        self._occupy(move_date=True)
        update_pickup_details(
            self.order,
            tenant=self.tenant,
            new_date=self.target_day,
            force=True,
            send_customer_mail=False,
        )
        audit = AuditLog.objects.get(
            tenant=self.tenant, target_id=self.order.pk, action="pickup_slot_changed"
        )
        self.assertTrue(audit.field_changes["forced"])

    def test_force_does_not_allow_nonexistent_slot(self) -> None:
        from orders.services.order_pickup_edit import update_pickup_details

        with self.assertRaises(ValueError):
            update_pickup_details(
                self.order,
                tenant=self.tenant,
                new_date=date(2026, 5, 19),
                force=True,
                send_customer_mail=False,
            )
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, self.day)

    def test_explicit_empty_time_allows_move_to_full_slot(self) -> None:
        from orders.services.order_pickup_edit import update_pickup_details

        self._occupy(move_date=True)
        update_pickup_details(
            self.order,
            tenant=self.tenant,
            new_date=self.target_day,
            new_slot_start=None,
            send_customer_mail=False,
        )
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, self.target_day)
        self.assertIsNone(self.order.pickup_time_start)

    def test_unchanged_destination_is_noop_even_when_full(self) -> None:
        from orders.services.order_pickup_edit import update_pickup_details

        self.assertFalse(
            update_pickup_details(
                self.order,
                tenant=self.tenant,
                new_date=self.day,
                new_location=self.location,
                new_slot_start=time(10),
                send_customer_mail=False,
            )
        )

    def test_foreign_tenant_cannot_change_order(self) -> None:
        other = Tenant.objects.create(name="Andere bakker", slug="andere-bakker")
        with self.assertRaises(ValueError):
            update_pickup_date(self.order, self.target_day, other, send_customer_mail=False)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, self.day)

    def test_audit_failure_rolls_back_all_fields_and_sends_no_mail(self) -> None:
        from orders.services.order_pickup_edit import update_pickup_details

        with patch("notifications.services.send_pickup_date_changed") as send:
            with self.captureOnCommitCallbacks(execute=True):
                with patch(
                    "orders.services.audit.log_pickup_slot_changed", side_effect=ValueError("test")
                ):
                    with self.assertRaises(ValueError):
                        update_pickup_details(
                            self.order,
                            tenant=self.tenant,
                            new_date=self.target_day,
                            new_location=self.target_location,
                            new_slot_start=None,
                        )
            send.assert_not_called()
        self.order.refresh_from_db()
        self.assertEqual(
            (self.order.pickup_date, self.order.pickup_location, self.order.pickup_time_start),
            (self.day, self.location, time(10)),
        )

    def test_outer_rollback_discards_date_mail(self) -> None:
        with patch("notifications.services.send_pickup_date_changed") as send:
            with self.captureOnCommitCallbacks(execute=True):
                with self.assertRaises(ValueError):
                    with transaction.atomic():
                        update_pickup_date(self.order, self.target_day, self.tenant)
                        raise ValueError("latere stap weigert")
            send.assert_not_called()

    def test_date_mail_observes_final_location_and_time_after_commit(self) -> None:
        from orders.services.order_pickup_edit import update_pickup_details

        with patch("notifications.services.send_pickup_date_changed") as send:
            with self.captureOnCommitCallbacks(execute=True):
                update_pickup_details(
                    self.order,
                    tenant=self.tenant,
                    new_date=self.target_day,
                    new_location=self.target_location,
                    new_slot_start=None,
                )
                send.assert_not_called()
            sent_order = send.call_args.args[0]
            self.assertEqual(sent_order.pickup_location, self.target_location)
            self.assertIsNone(sent_order.pickup_time_start)
