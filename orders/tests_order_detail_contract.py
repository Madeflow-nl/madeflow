"""Orderdetail-contract: gezamenlijk einddoel, rollback en mail na commit."""

from __future__ import annotations

from datetime import date, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from core.models.audit_log import ActorType, AuditLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.forms import OrderDetailEditForm
from orders.models import Order, PickupLocation, PickupSlot
from orders.services.order_edit import OrderEditNotAllowed
from orders.services.order_slot_edit import validate_pickup_destination
from orders.services.slot_capacity import SlotFullError

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse


class OrderDetailContractTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        today = timezone.localdate()
        clock = patch("orders.views.order_detail.date", wraps=date)
        clock.start().today.return_value = today
        self.addCleanup(clock.stop)
        self.old_date = today + timedelta(days=7)
        self.new_date = today + timedelta(days=8)
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.old_location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel A")
        self.new_location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel B")
        self.slot = PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.new_location,
            weekday=self.new_date.isoweekday(),
            start_time=time(10),
            end_time=time(11),
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=self.old_date,
            pickup_location=self.old_location,
            pickup_time_start=time(9),
            is_seen=False,
        )
        self.url = reverse("orders:detail", args=[self.order.pk])
        self.events: list[tuple[Any, ...]] = []
        for event, function in (
            ("date", "send_pickup_date_changed"),
            ("location", "send_pickup_location_changed"),
        ):
            mail_patch = patch(
                f"notifications.services.{function}",
                side_effect=lambda order, event=event, **kw: self._snapshot(event, order),
            )
            mail_patch.start()
            self.addCleanup(mail_patch.stop)

    def _snapshot(self, event: str, order: Order) -> None:
        saved = Order.objects.for_tenant(self.tenant).get(pk=order.pk)
        actions = list(
            AuditLog.objects.for_tenant(self.tenant)
            .filter(target_id=order.pk)
            .order_by("pk")
            .values_list("action", flat=True)
        )
        self.events.append(
            (
                event,
                saved.pickup_date,
                saved.pickup_location_id,
                saved.pickup_time_start,
                saved.is_seen,
                actions,
            )
        )

    def _post(self, values: dict[str, Any]) -> _MonkeyPatchedWSGIResponse:
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                self.url, values, HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}"
            )
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        return response

    def _combined_values(self, notify: bool = True) -> dict[str, Any]:
        return {
            "pickup_date": self.new_date.isoformat(),
            "pickup_location": self.new_location.pk,
            "pickup_time_start": "10:00",
            "notify_customer": str(notify).lower(),
        }

    def _assert_original_values(self) -> None:
        self.order.refresh_from_db()
        self.assertTrue(self.order.is_seen)
        self.assertEqual(self.order.pickup_date, self.old_date)
        self.assertEqual(self.order.pickup_location_id, self.old_location.pk)
        self.assertEqual(self.order.pickup_time_start, time(9))
        self.assertEqual(self.events, [])
        self.assertFalse(AuditLog.objects.for_tenant(self.tenant).exists())

    def test_invalid_post_is_seen_before_form_validation_without_following_redirect(self) -> None:
        original = OrderDetailEditForm.is_valid
        seen_at_validation = []

        def validate(form: OrderDetailEditForm) -> bool:
            self.order.refresh_from_db()
            seen_at_validation.append(self.order.is_seen)
            return original(form)

        with patch.object(OrderDetailEditForm, "is_valid", autospec=True, side_effect=validate):
            response = self._post({"pickup_date": "geen-datum"})
        self.assertEqual(seen_at_validation, [True])
        self._assert_original_values()
        self.assertEqual(
            [str(message) for message in get_messages(response.wsgi_request)],
            ["Ongeldig datum formaat."],
        )

    def test_slot_already_full_prevents_date_and_location_writes(self) -> None:
        self.slot.capacity_override = 0
        self.slot.save(update_fields=["capacity_override"])
        response = self._post(self._combined_values())
        self._assert_original_values()
        self.assertEqual(
            [str(message) for message in get_messages(response.wsgi_request)],
            ["Tijdsblok 10:00-11:00 is vol."],
        )

    def _assert_late_slot_failure(self, notify: bool) -> None:
        tentative = []

        def full(order: Order, **kwargs: Any) -> None:
            if not kwargs.get("lock"):
                return validate_pickup_destination(order, **kwargs)
            saved = Order.objects.for_tenant(self.tenant).get(pk=order.pk)
            tentative.append((saved.pickup_date, saved.pickup_location_id))
            raise SlotFullError(time(10), time(11))

        with patch("orders.services.order_slot_edit.validate_pickup_destination", side_effect=full):
            response = self._post(self._combined_values(notify))
        self.assertEqual(tentative, [(self.new_date, self.new_location.pk)])
        self._assert_original_values()
        self.assertIsNone(self.order.pickup_date_changed_sent_at)
        self.assertEqual(
            [str(message) for message in get_messages(response.wsgi_request)],
            ["Dit tijdsblok is vol. Bevestig in het venster om toch op te slaan."],
        )

    def test_late_slot_failure_rolls_back_fields_audits_and_both_mails(self) -> None:
        self._assert_late_slot_failure(notify=True)

    def test_notify_false_does_not_escape_rollback_on_late_slot_failure(self) -> None:
        self._assert_late_slot_failure(notify=False)

    def test_successful_combined_edit_mails_final_destination_after_commit(self) -> None:
        response = self._post(self._combined_values())
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_time_start, time(10))
        self.assertEqual(
            [(event[0], event[1], event[2], event[3]) for event in self.events],
            [
                (kind, self.new_date, self.new_location.pk, time(10))
                for kind in ("date", "location")
            ],
        )
        actions = ["pickup_location_changed", "pickup_date_changed", "pickup_slot_changed"]
        self.assertEqual(
            list(
                AuditLog.objects.for_tenant(self.tenant)
                .filter(target_id=self.order.pk)
                .order_by("pk")
                .values_list("action", "actor_type", "actor_user_id")
            ),
            [(action, ActorType.STAFF, self.user.pk) for action in actions],
        )
        self.assertTrue(all(event[-1] == actions for event in self.events))
        self.assertIn("per mail", str(list(get_messages(response.wsgi_request))[0]))

    def test_absent_date_and_slot_are_unchanged_but_empty_values_have_meaning(self) -> None:
        self._post({})
        self._assert_original_values()
        response = self._post({"pickup_date": ""})
        self._assert_original_values()
        self.assertIn(
            "Afhaaldatum is verplicht.", [str(m) for m in get_messages(response.wsgi_request)]
        )
        self._post({"pickup_time_start": ""})
        self.order.refresh_from_db()
        self.assertIsNone(self.order.pickup_time_start)
        self.assertEqual(self.order.pickup_date, self.old_date)
        self.assertEqual(self.events, [])

    def test_foreign_order_is_not_seen_or_modified_by_get_or_post(self) -> None:
        foreign = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            total=Decimal("5.00"),
            status="processing",
            order_date=timezone.now(),
            is_seen=False,
        )
        url = reverse("orders:detail", args=[foreign.pk])
        for method in (self.client.get, self.client.post):
            response = method(url, HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}")
            self.assertEqual(response.status_code, 404)
        foreign.refresh_from_db()
        self.assertFalse(foreign.is_seen)
        self.assertEqual(self.events, [])
        self.assertFalse(AuditLog.objects.exists())

    def test_empty_service_error_still_redirects_without_success_message(self) -> None:
        with patch(
            "orders.services.order_pickup_edit.update_pickup_details",
            side_effect=OrderEditNotAllowed(""),
        ):
            response = self._post({"pickup_time_start": ""})
        self._assert_original_values()
        self.assertEqual(list(get_messages(response.wsgi_request)), [])
