"""Tests voor de bakker-melding bij een volgeboekte afhaaldag (COMMIT_6b)."""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from django.core import mail
from django.utils import timezone

from alerts.models import Alert
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation, PickupSlot, SlotFullNotification
from orders.services.slot_full_notify import notify_if_day_full


class SlotFullNotifyTests(MadeFlowTestCase):
    SLOT_DATE = date(2026, 6, 8)  # maandag

    def setUp(self) -> None:
        super().setUp()
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 2
        self.tenant.notification_preference = "both"
        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.save()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True
        )
        for start, end in ((time(9, 0), time(10, 0)), (time(10, 0), time(11, 0))):
            PickupSlot.objects.create(
                tenant=self.tenant,
                location=self.location,
                weekday=1,
                start_time=start,
                end_time=end,
            )

    def _fill(self, start: time, n: int) -> None:
        for _ in range(n):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="processing",
                order_date=timezone.now(),
                total=Decimal("5.00"),
                pickup_date=self.SLOT_DATE,
                pickup_location=self.location,
                pickup_time_start=start,
            )

    def _fill_day(self) -> None:
        self._fill(time(9, 0), 2)
        self._fill(time(10, 0), 2)

    def _alerts(self) -> int:
        return Alert.objects.filter(tenant=self.tenant, alert_type="slot_full").count()

    def test_full_day_creates_alert_mail_and_record(self) -> None:
        self._fill_day()
        notify_if_day_full(self.tenant, self.location, self.SLOT_DATE)
        self.assertEqual(self._alerts(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(
            SlotFullNotification.objects.filter(
                tenant=self.tenant, location=self.location, date=self.SLOT_DATE
            ).exists()
        )

    def test_dedup_second_call_does_nothing(self) -> None:
        self._fill_day()
        notify_if_day_full(self.tenant, self.location, self.SLOT_DATE)
        notify_if_day_full(self.tenant, self.location, self.SLOT_DATE)
        self.assertEqual(self._alerts(), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_no_notify_when_day_not_full(self) -> None:
        self._fill(time(9, 0), 2)
        self._fill(time(10, 0), 1)  # nog ruimte
        notify_if_day_full(self.tenant, self.location, self.SLOT_DATE)
        self.assertEqual(self._alerts(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_preference_email_only(self) -> None:
        self.tenant.notification_preference = "email"
        self.tenant.save(update_fields=["notification_preference"])
        self._fill_day()
        notify_if_day_full(self.tenant, self.location, self.SLOT_DATE)
        self.assertEqual(self._alerts(), 0)
        self.assertEqual(len(mail.outbox), 1)

    def test_preference_inbox_only(self) -> None:
        self.tenant.notification_preference = "inbox"
        self.tenant.save(update_fields=["notification_preference"])
        self._fill_day()
        notify_if_day_full(self.tenant, self.location, self.SLOT_DATE)
        self.assertEqual(self._alerts(), 1)
        self.assertEqual(len(mail.outbox), 0)

    def test_feature_off_no_notify(self) -> None:
        self._fill_day()
        self.location.time_slots_enabled = False
        self.location.save(update_fields=["time_slots_enabled"])
        notify_if_day_full(self.tenant, self.location, self.SLOT_DATE)
        self.assertEqual(self._alerts(), 0)
        self.assertEqual(len(mail.outbox), 0)
