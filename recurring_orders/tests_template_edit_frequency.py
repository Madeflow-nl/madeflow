"""Tests voor COMMIT_22: frequency wijzigen.

Apart van `tests_template_edit.py` vanwege architecture-size-budget (max 400
regels per file). Hergebruikt `_BaseTemplateEditTestCase` daaruit voor fixtures.
"""

from __future__ import annotations

from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from core.models.audit_log import ActorType, AuditLog
from orders.models import PickupLocation
from recurring_orders.models import OrderSchedule
from recurring_orders.serializers import FrequencyUpdateSerializer
from recurring_orders.services.template_edit import (
    FrequencyLocationMismatchError,
    InvalidFrequencyConfigError,
    update_frequency,
    update_template_location,
)
from recurring_orders.tests_template_edit import _BaseTemplateEditTestCase


class FrequencyUpdateSerializerTests(_BaseTemplateEditTestCase):
    def test_valid_weekly(self) -> None:
        s = FrequencyUpdateSerializer(data={"frequency": "weekly"})
        self.assertTrue(s.is_valid(), s.errors)

    def test_specific_weekdays_requires_mask(self) -> None:
        s = FrequencyUpdateSerializer(data={"frequency": "specific_weekdays", "weekday_mask": []})
        self.assertFalse(s.is_valid())
        self.assertIn("weekday_mask", s.errors)

    def test_custom_interval_requires_interval_days(self) -> None:
        s = FrequencyUpdateSerializer(data={"frequency": "custom_interval"})
        self.assertFalse(s.is_valid())
        self.assertIn("interval_days", s.errors)

    def test_interval_days_out_of_range(self) -> None:
        s = FrequencyUpdateSerializer(data={"frequency": "custom_interval", "interval_days": 500})
        self.assertFalse(s.is_valid())


class UpdateFrequencyServiceTests(_BaseTemplateEditTestCase):
    def test_weekly_to_biweekly_houdt_de_geplande_keer(self) -> None:
        """Keuze 1a (3 okt): zonder klaarstaande bestelling blijft de geplande volgende keer."""
        gepland = self.schedule.next_run_date
        update_frequency(self.schedule, "biweekly", [], None, actor_user=self.user)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.frequency, "biweekly")
        self.assertEqual(self.schedule.next_run_date, gepland)

    def test_to_specific_weekdays_with_mask(self) -> None:
        update_frequency(self.schedule, "specific_weekdays", [0, 3], None, actor_user=self.user)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.frequency, "specific_weekdays")
        self.assertEqual(self.schedule.weekday_mask, [0, 3])
        self.assertIn(self.schedule.next_run_date.weekday(), [0, 3])

    def test_to_custom_interval(self) -> None:
        gepland = self.schedule.next_run_date
        update_frequency(self.schedule, "custom_interval", [], 10, actor_user=self.user)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.interval_days, 10)
        self.assertEqual(self.schedule.next_run_date, gepland)

    def test_invalid_combination_raises(self) -> None:
        with self.assertRaises(InvalidFrequencyConfigError):
            update_frequency(self.schedule, "specific_weekdays", [], None, actor_user=self.user)

    def test_switching_from_specific_weekdays_clears_mask(self) -> None:
        """Stale-data-safe: na switch naar weekly worden mask/interval gewist."""
        self.schedule.frequency = "specific_weekdays"
        self.schedule.weekday_mask = [0, 3]
        self.schedule.save(update_fields=["frequency", "weekday_mask"])
        update_frequency(self.schedule, "weekly", [], None, actor_user=self.user)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.weekday_mask, [])
        self.assertIsNone(self.schedule.interval_days)

    def test_audit_log(self) -> None:
        old_freq = self.schedule.frequency
        old_next = self.schedule.next_run_date
        update_frequency(
            self.schedule, "monthly", [], None, actor_user=self.user, actor_type=ActorType.CUSTOMER
        )
        ct = ContentType.objects.get_for_model(OrderSchedule)
        log = AuditLog.objects.filter(
            tenant=self.tenant,
            target_content_type=ct,
            target_id=self.schedule.pk,
            action="frequency_changed",
        ).first()
        assert log is not None
        self.assertEqual(log.field_changes["frequency"]["old"], old_freq)
        self.assertEqual(log.field_changes["frequency"]["new"], "monthly")
        self.assertEqual(log.field_changes["next_run_date"]["old"], old_next.isoformat())


class FrequencyLocationOverlapTests(_BaseTemplateEditTestCase):
    """Edge: mask + locatie open_days moeten overlappen, anders cron-broken state."""

    def test_update_frequency_blocked_if_mask_no_overlap_with_location(self) -> None:
        # Locatie open alleen op woensdag (ISO 3)
        self.location.open_days = [3]
        self.location.save(update_fields=["open_days"])
        # Probeer mask [maandag, donderdag] (Python 0, 3) = ISO {1, 4}
        with self.assertRaises(FrequencyLocationMismatchError):
            update_frequency(self.schedule, "specific_weekdays", [0, 3], None, actor_user=self.user)

    def test_update_location_blocked_if_no_overlap_with_existing_mask(self) -> None:
        # Set schedule naar specific_weekdays mask [ma, do]
        self.schedule.frequency = "specific_weekdays"
        self.schedule.weekday_mask = [0, 3]
        # Forceer next_run_date op een woensdag zodat de open_day check op de nieuwe
        # locatie (alleen woensdag open) slaagt en de overlap-check als laatste raakt.
        today = timezone.localdate()
        days_ahead = (2 - today.weekday()) % 7  # 2 = woensdag in Python convention
        if days_ahead == 0:
            days_ahead = 7
        self.schedule.next_run_date = today + timedelta(days=days_ahead)
        self.schedule.save(update_fields=["frequency", "weekday_mask", "next_run_date"])
        other = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Alleen woensdag",
            address="Wo-straat 1, 0000 AA Stad",
            open_days=[3],  # ISO 3 = woensdag
        )
        with self.assertRaises(FrequencyLocationMismatchError):
            update_template_location(self.schedule, new_location=other, actor_user=self.user)


class UpdateFrequencyEndpointTests(_BaseTemplateEditTestCase):
    def _url(self, pk: int) -> str:
        return f"/api/order-schedules/{pk}/wijzig/"

    def test_endpoint_happy_path(self) -> None:
        r = self.client.post(
            self._url(self.schedule.id),
            data={"ritme": {"frequency": "biweekly"}},
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.frequency, "biweekly")

    def test_endpoint_400_on_invalid_combination(self) -> None:
        r = self.client.post(
            self._url(self.schedule.id),
            data={"ritme": {"frequency": "custom_interval", "interval_days": 1000}},
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 400)
