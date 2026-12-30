"""Sla over raakt de eerstvolgende levering (COMMIT_10, beslissing 3 van 29 sep 2026).

Fixtures uit `tests_services_extra_in_order`: FIXED_NOW woensdag 6 mei 2026 12:00,
cutoff 18:00 + 2 dagen, schedule met `next_run_date` 15 mei en een klaarstaande
bestelling voor vrijdag 8 mei (nog te wijzigen).
"""

from __future__ import annotations

from datetime import date, datetime
from unittest.mock import patch

from django.utils import timezone

from core.models import ActivityLog
from recurring_orders.models import ScheduleExtraLine
from recurring_orders.services.create import skip_next_run
from recurring_orders.services.skip_levering import (
    bepaal_skip,
    sla_klaarstaande_over,
)
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

_ENQUEUE_EXTRA = "notifications.email_queue.enqueue.enqueue"
_ENQUEUE_PAUZE = "recurring_orders.services.create.enqueue"


class BepaalSkipTests(_ExtraInOrderBase):
    def test_e1_klaarstaand(self) -> None:
        doel = bepaal_skip(self.schedule)
        self.assertEqual(doel.soort, "klaarstaand")
        self.assertEqual(doel.datum, date(2026, 5, 8))
        self.assertEqual(doel.volgende, date(2026, 5, 15))

    def test_e2_vast(self) -> None:
        self.klaar.delete()
        vast = self._klaarstaand(date(2026, 5, 7))
        doel = bepaal_skip(self.schedule)
        self.assertEqual(doel.soort, "run")
        self.assertEqual(doel.vast, vast)
        self.assertEqual(doel.datum, date(2026, 5, 15))
        self.assertEqual(doel.volgende, date(2026, 5, 22))

    def test_e3_niets_klaar(self) -> None:
        self.klaar.delete()
        doel = bepaal_skip(self.schedule)
        self.assertEqual(doel.soort, "run")
        self.assertIsNone(doel.vast)
        self.assertEqual(doel.datum, date(2026, 5, 15))


class SlaKlaarstaandeOverTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])

    def test_annuleert_precies_de_klaarstaande_bestelling(self) -> None:
        with patch(_ENQUEUE_PAUZE):
            skip_next_run(self.schedule, actor_user=self.user)
        self.klaar.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(self.klaar.status, "cancelled")
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 15))
        self.assertTrue(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="recurring_order_cancelled_by_skip", target_id=self.klaar.pk)
            .exists()
        )

    def test_extra_in_de_bestelling_schuift_mee(self) -> None:
        with patch(_ENQUEUE_EXTRA):
            extra = self._voeg_toe(self.croissant, 2)
        with patch(_ENQUEUE_PAUZE):
            skip_next_run(self.schedule, actor_user=self.user)
        extra.refresh_from_db()
        self.assertIsNone(extra.consumed_at)
        self.assertIsNone(extra.consumed_order)
        self.assertIsNone(extra.consumed_order_line)

    def test_meeschuivende_extra_telt_op_bij_een_open_extra(self) -> None:
        with patch(_ENQUEUE_EXTRA):
            self._voeg_toe(self.croissant, 2)
        ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.croissant,
            quantity=3,
            created_by_actor="customer",
        )
        with patch(_ENQUEUE_PAUZE):
            skip_next_run(self.schedule, actor_user=self.user)
        open_extras = ScheduleExtraLine.objects.for_tenant(self.tenant).filter(
            schedule=self.schedule, consumed_at__isnull=True
        )
        self.assertEqual(open_extras.count(), 1)
        self.assertEqual(open_extras.get().quantity, 5)

    def test_bevestiging_noemt_de_overgeslagen_dag(self) -> None:
        with (
            patch(_ENQUEUE_PAUZE) as enqueue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            skip_next_run(self.schedule, actor_user=self.user)
        ids = enqueue.call_args.kwargs["context_ids"]
        self.assertEqual(ids["skipped_date"], "2026-05-08")
        self.assertEqual(ids["resume_date"], "2026-05-15")

    def test_vastliggende_bestelling_blijft_staan(self) -> None:
        self.klaar.delete()
        vast = self._klaarstaand(date(2026, 5, 7))
        self.assertIsNone(
            sla_klaarstaande_over(self.schedule, actor_user=self.user, actor_type=None)
        )
        with patch(_ENQUEUE_PAUZE):
            skip_next_run(self.schedule, actor_user=self.user)
        vast.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(vast.status, "processing")
        self.assertEqual(self.schedule.volgende_levering, date(2026, 5, 22))

    def test_klik_na_de_cutoff_beslist_opnieuw(self) -> None:
        # De kaart zei "8 mei", maar de klik komt om 18:01: dan de geplande run.
        self.assertEqual(bepaal_skip(self.schedule).soort, "klaarstaand")
        na_cutoff = timezone.make_aware(datetime(2026, 5, 6, 18, 1))
        with patch("django.utils.timezone.now", return_value=na_cutoff), patch(_ENQUEUE_PAUZE):
            skip_next_run(self.schedule, actor_user=self.user)
        self.klaar.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(self.klaar.status, "processing")
        self.assertEqual(self.schedule.volgende_levering, date(2026, 5, 22))


class SkipMailTests(_ExtraInOrderBase):
    def test_mail_noemt_de_overgeslagen_levering(self) -> None:
        from notifications.email_queue._renderers import render_auto_recurring_paused

        subject, html, _plain, _from = render_auto_recurring_paused(
            self.tenant.id,
            {
                "schedule_id": self.schedule.pk,
                "resume_date": "2026-05-15",
                "skipped_date": "2026-05-08",
            },
        )
        self.assertEqual(subject, "Je levering van vrijdag 08 mei is overgeslagen")
        self.assertIn("Je levering van vrijdag 08 mei gaat niet door.", " ".join(html.split()))

    def test_pauzemail_zonder_overgeslagen_dag_blijft_gelijk(self) -> None:
        from notifications.email_queue._renderers import render_auto_recurring_paused

        subject, _html, _plain, _from = render_auto_recurring_paused(
            self.tenant.id, {"schedule_id": self.schedule.pk, "resume_date": "2026-05-15"}
        )
        self.assertEqual(subject, "Je vaste bestelling is gepauzeerd")
