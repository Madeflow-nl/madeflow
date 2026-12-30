"""Tests voor COMMIT_23: single-skip + window-pauze met audit-log.

Aparte file (zoals tripwire T3 voorschrijft) - hergebruikt fixtures uit
`tests_template_edit._BaseTemplateEditTestCase`.
"""

from __future__ import annotations

from datetime import date, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from core.models.audit_log import ActorType, AuditLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from recurring_orders.models import OrderSchedule, ScheduleOrderLink
from recurring_orders.services.create import (
    ScheduleValidationError,
    pause_schedule,
    resume_schedule,
    skip_next_run,
)
from recurring_orders.tests_template_edit import _BaseTemplateEditTestCase


class SkipNextRunTests(_BaseTemplateEditTestCase):
    def test_skip_shifts_next_run_date_one_afhaal(self) -> None:
        # Weekly: de eerstvolgende afhaal na de huidige = +7 dagen.
        next_run = self.schedule.next_run_date
        skip_next_run(self.schedule, actor_user=self.user, actor_type=ActorType.CUSTOMER)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.volgende_levering, next_run + timedelta(days=7))
        # Skip schuift de datum door, het gebruikt geen paused_until-marker.
        self.assertIsNone(self.schedule.paused_until)

    def test_skip_audit_log(self) -> None:
        next_run = self.schedule.next_run_date
        skip_next_run(self.schedule, actor_user=self.user, actor_type=ActorType.CUSTOMER)
        ct = ContentType.objects.get_for_model(OrderSchedule)
        log = AuditLog.objects.filter(
            tenant=self.tenant,
            target_content_type=ct,
            target_id=self.schedule.pk,
            action="next_run_date_changed",
        ).first()
        assert log is not None
        self.assertEqual(log.actor_type, ActorType.CUSTOMER)
        self.assertEqual(log.field_changes["next_run_date"]["old"], next_run.isoformat())
        self.assertEqual(
            log.field_changes["next_run_date"]["new"],
            (next_run + timedelta(days=7)).isoformat(),
        )

    def test_skip_endpoint(self) -> None:
        next_run = self.schedule.next_run_date
        r = self.client.post(
            f"/api/order-schedules/{self.schedule.id}/skip-next-run/",
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.volgende_levering, next_run + timedelta(days=7))


class WindowPauseTests(_BaseTemplateEditTestCase):
    def test_window_pause_sets_paused_until_to_chosen_date(self) -> None:
        until = timezone.localdate() + timedelta(days=30)
        pause_schedule(
            self.schedule, until_date=until, actor_user=self.user, actor_type=ActorType.CUSTOMER
        )
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.paused_until, until)

    def test_window_pause_with_past_date_blocked(self) -> None:
        past = timezone.localdate() - timedelta(days=1)
        with self.assertRaises(ScheduleValidationError):
            pause_schedule(self.schedule, until_date=past, actor_user=self.user)

    def test_window_pause_audit_log_kind_window(self) -> None:
        until = timezone.localdate() + timedelta(days=30)
        pause_schedule(
            self.schedule, until_date=until, actor_user=self.user, actor_type=ActorType.CUSTOMER
        )
        ct = ContentType.objects.get_for_model(OrderSchedule)
        log = AuditLog.objects.filter(
            tenant=self.tenant,
            target_content_type=ct,
            target_id=self.schedule.pk,
            action="schedule_paused",
        ).first()
        assert log is not None
        self.assertEqual(log.field_changes["kind"], "window_pause")
        self.assertEqual(log.field_changes["paused_until"]["new"], until.isoformat())


class ResumeRegressionTests(_BaseTemplateEditTestCase):
    """Regression: bestaande resume-flow blijft werken."""

    def test_resume_clears_paused_until(self) -> None:
        self.schedule.paused_until = timezone.localdate() + timedelta(days=14)
        self.schedule.save(update_fields=["paused_until"])
        resume_schedule(self.schedule)
        self.schedule.refresh_from_db()
        self.assertIsNone(self.schedule.paused_until)


class PausePreviewEndpointTests(_BaseTemplateEditTestCase):
    """COMMIT_7: read-only preview van de eerste afhaal na de pauze-tot-datum."""

    def _url(self, until: date) -> str:
        return (
            f"/api/order-schedules/{self.schedule.id}/pause-preview/"
            f"?until_date={until.isoformat()}"
        )

    def test_preview_returns_resume_after_until(self) -> None:
        until = timezone.localdate() + timedelta(days=20)
        r = self.client.get(self._url(until))
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertIn("resume_date_display", data)
        self.assertGreater(date.fromisoformat(data["resume_date"]), until)

    def test_preview_past_date_gives_400(self) -> None:
        past = timezone.localdate() - timedelta(days=1)
        r = self.client.get(self._url(past))
        self.assertEqual(r.status_code, 400)

    def test_preview_unknown_schedule_gives_404(self) -> None:
        until = timezone.localdate() + timedelta(days=10)
        r = self.client.get(
            f"/api/order-schedules/999999/pause-preview/?until_date={until.isoformat()}"
        )
        self.assertEqual(r.status_code, 404)

    def _daily_schedule(self) -> OrderSchedule:
        # Dag-interval: first_run_after raakt de iteratie-cap (366) bij een
        # pauze > ~1 jaar, wat een nette 400 moet geven i.p.v. een 500.
        return OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            frequency="custom_interval",
            interval_days=1,
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate(),
            created_by_tenant=True,
        )

    def test_preview_cap_gives_400_not_500(self) -> None:
        daily = self._daily_schedule()
        until = timezone.localdate() + timedelta(days=400)
        r = self.client.get(
            f"/api/order-schedules/{daily.id}/pause-preview/?until_date={until.isoformat()}"
        )
        self.assertEqual(r.status_code, 400)

    def test_pause_cap_gives_400_not_500(self) -> None:
        daily = self._daily_schedule()
        until = timezone.localdate() + timedelta(days=400)
        r = self.client.post(
            f"/api/order-schedules/{daily.id}/pause/",
            {"until_date": until.isoformat()},
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 400)


class WindowPauseCancellationTests(FrozenTimeMixin, MadeFlowTestCase):
    """COMMIT_5: pauze schuift door op afhaaldatum + annuleert venster-orders.

    FIXED_NOW = woensdag 6 mei 2026. Cutoff: 18:00 + 2 dagen, dus een pickup
    vóór 8 mei ligt na de cutoff (in de pipeline), een pickup daarna ervoor.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 2
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        if not self.customer.email:
            self.customer.email = "klant@example.com"
            self.customer.save(update_fields=["email"])
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        # Wekelijkse afspraak, eerstvolgende afhaal woensdag 13 mei.
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            frequency="weekly",
            start_date=date(2026, 5, 13),
            next_run_date=date(2026, 5, 13),
            created_by_tenant=True,
        )

    def _linked_order(self, run_date: date, *, status: str = "processing") -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=run_date,
            pickup_location=self.location,
        )
        ScheduleOrderLink.objects.create(schedule=self.schedule, order=order, run_date=run_date)
        return order

    def test_pause_shifts_next_run_to_first_afhaal_after_until(self) -> None:
        # Pauze tot en met woensdag 27 mei -> eerste afhaal daarna = 3 juni.
        pause_schedule(self.schedule, until_date=date(2026, 5, 27), actor_user=self.user)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, date(2026, 6, 3))
        self.assertEqual(self.schedule.paused_until, date(2026, 5, 27))

    def test_pause_cancels_precutoff_window_order(self) -> None:
        # Afhaal 20 mei ligt ruim vóór de cutoff -> mag geannuleerd worden.
        order = self._linked_order(date(2026, 5, 20))
        pause_schedule(self.schedule, until_date=date(2026, 5, 27), actor_user=self.user)
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")

    def test_pause_keeps_postcutoff_window_order_in_pipeline(self) -> None:
        # Afhaal 7 mei ligt na de cutoff (< vandaag+2) -> zit in de pipeline.
        order = self._linked_order(date(2026, 5, 7))
        pause_schedule(self.schedule, until_date=date(2026, 5, 27), actor_user=self.user)
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    def test_pause_sends_one_confirmation_and_no_per_order_mail(self) -> None:
        self._linked_order(date(2026, 5, 20))
        with (
            patch("recurring_orders.services.create.enqueue") as mock_enqueue,
            patch(
                "orders.services._order_status_email.enqueue_order_cancelled"
            ) as mock_cancel_mail,
            self.captureOnCommitCallbacks(execute=True),
        ):
            pause_schedule(self.schedule, until_date=date(2026, 5, 27), actor_user=self.user)
        mock_cancel_mail.assert_not_called()
        self.assertEqual(mock_enqueue.call_count, 1)
        self.assertEqual(mock_enqueue.call_args.kwargs["mail_type"], "auto_recurring_paused")
        self.assertEqual(mock_enqueue.call_args.kwargs["context_ids"]["resume_date"], "2026-06-03")

    def test_Lars_scenario_end_to_end(self) -> None:
        # Wekelijkse afspraak, order voor 20 mei staat al klaar; pauze tot en met
        # 27 mei ruimt die op zonder klant-mail en de eerste afhaal wordt 3 juni.
        in_window = self._linked_order(date(2026, 5, 20))
        pause_schedule(self.schedule, until_date=date(2026, 5, 27), actor_user=self.user)
        in_window.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(in_window.status, "cancelled")
        self.assertEqual(self.schedule.next_run_date, date(2026, 6, 3))

    def test_skip_cancels_precutoff_upcoming_order(self) -> None:
        # Aankomende afhaal 13 mei (vóór cutoff) wordt overgeslagen + geannuleerd,
        # de volgende afhaal wordt 20 mei.
        upcoming = self._linked_order(date(2026, 5, 13))
        skip_next_run(self.schedule, actor_user=self.user)
        upcoming.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(upcoming.status, "cancelled")
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 20))

    def test_skip_raakt_precies_een_levering(self) -> None:
        # De order voor 13 mei staat al klaar (vóór de cutoff) en de generator heeft
        # next_run_date al doorgezet naar 20 mei. Sla over bedoelt de eerstvolgende
        # levering (beslissing 3, 29 sep): 13 mei vervalt, 20 mei blijft staan.
        # Nooit allebei (de fout van vóór COMMIT_02).
        self.schedule.next_run_date = date(2026, 5, 20)
        self.schedule.save(update_fields=["next_run_date"])
        ready = self._linked_order(date(2026, 5, 13))
        skip_next_run(self.schedule, actor_user=self.user)
        ready.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(ready.status, "cancelled")
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 20))

    def test_skip_met_vastliggende_order_slaat_de_run_erna_over(self) -> None:
        # 7 mei ligt na de cutoff: niet over te slaan. Sla over raakt dan de
        # geplande run (13 mei) en laat de order van 7 mei staan.
        vast = self._linked_order(date(2026, 5, 7))
        skip_next_run(self.schedule, actor_user=self.user)
        vast.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(vast.status, "processing")
        self.assertEqual(self.schedule.volgende_levering, date(2026, 5, 20))
