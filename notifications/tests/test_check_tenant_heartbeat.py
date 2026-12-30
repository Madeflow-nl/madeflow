"""Tests voor het intraday-hartslagalarm-command (COMMIT_8).

FrozenTimeMixin: woensdag 2026-05-06 12:00, dus de check draait met as_of=12:00
en de baseline-woensdagen zijn 2026-04-29/-22/-15/-08.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from notifications.models import HeartbeatAlarm
from orders.models import Order
from products.models import PriceCategory

BASELINE_WED = [date(2026, 4, 29), date(2026, 4, 22), date(2026, 4, 15), date(2026, 4, 8)]
_OLD = datetime(2026, 1, 1, 12, 0)
_SEND = "notifications.management.commands.check_tenant_heartbeat.send_email"


@override_settings(PLATFORM_DIGEST_EMAIL="platform@madeflow.nl")
class CheckTenantHeartbeatTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.lt = Tenant.objects.create(
            name="Live Bakker", slug="livebakker", domain="livebakker.nl", is_demo=False
        )
        Tenant.objects.filter(pk=self.lt.pk).update(created_at=timezone.make_aware(_OLD))
        pc = PriceCategory.objects.create(
            tenant=self.lt, name="Retail", slug="retail-lb", is_default=True
        )
        self.cust = Customer.objects.create(tenant=self.lt, name="Klant", price_category=pc)

    def _orders_at(self, day: date, hour: int, n: int) -> None:
        dt = timezone.make_aware(datetime(day.year, day.month, day.day, hour, 0))
        for _ in range(n):
            Order.objects.create(
                tenant=self.lt,
                customer=self.cust,
                status="processing",
                order_date=dt,
                total=Decimal("10.00"),
            )

    def _make_deviation(self) -> None:
        # Baseline 15 om 09:00 op elke baseline-woensdag; vandaag 0 -> afwijking.
        for d in BASELINE_WED:
            self._orders_at(d, 9, 15)

    def test_alarm_sent_and_deduped(self) -> None:
        self._make_deviation()
        with patch(_SEND, return_value=True) as mock_send:
            call_command("check_tenant_heartbeat")
            call_command("check_tenant_heartbeat")  # zelfde dag opnieuw
        # 1 mail (dedupe voorkomt de tweede), 1 marker.
        self.assertEqual(mock_send.call_count, 1)
        self.assertEqual(HeartbeatAlarm.objects.filter(tenant=self.lt).count(), 1)

    def test_no_deviation_no_mail(self) -> None:
        self._make_deviation()
        self._orders_at(date(2026, 5, 6), 9, 15)  # vandaag ook 15 -> normaal
        with patch(_SEND, return_value=True) as mock_send:
            call_command("check_tenant_heartbeat")
        mock_send.assert_not_called()
        self.assertFalse(HeartbeatAlarm.objects.exists())

    def test_mail_failure_rolls_back_marker(self) -> None:
        self._make_deviation()
        with patch(_SEND, return_value=False), self.assertRaises(CommandError):
            call_command("check_tenant_heartbeat")
        # Marker teruggedraaid zodat de 17:00-run hertryt.
        self.assertFalse(HeartbeatAlarm.objects.exists())

    @override_settings(PLATFORM_DIGEST_EMAIL="")
    def test_no_recipient_no_marker(self) -> None:
        self._make_deviation()
        with patch(_SEND, return_value=True) as mock_send:
            call_command("check_tenant_heartbeat")
        mock_send.assert_not_called()
        self.assertFalse(HeartbeatAlarm.objects.exists())
