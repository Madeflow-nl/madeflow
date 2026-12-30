"""Stoppen en klaarstaande bestellingen (COMMIT_12, beslissing 6 van 29 sep 2026).

Fixtures uit `tests_services_extra_in_order`: FIXED_NOW woensdag 6 mei 2026 12:00,
cutoff 18:00 + 2 dagen, klaarstaande bestelling voor vrijdag 8 mei (nog te wijzigen).
"""

from __future__ import annotations

import json
from datetime import date
from unittest.mock import patch

from django.utils import translation

from core.models import ActivityLog
from recurring_orders import tests_api_extra_lines as api_tests
from recurring_orders.models import ScheduleExtraLine
from recurring_orders.services.create import stop_schedule
from recurring_orders.services.levering_preview import stop_preview
from recurring_orders.services.stop_levering import (
    annuleer_klaarstaande_bij_stop,
    klaarstaande_bij_stop,
)
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

_ENQUEUE_EXTRA = "notifications.email_queue.enqueue.enqueue"


class StopKlaarstaandTests(_ExtraInOrderBase):
    def test_klaarstaande_voor_de_cutoff_vervalt(self) -> None:
        stop_schedule(self.schedule, actor_user=self.user, annuleer_klaarstaande=True)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "cancelled")
        self.assertTrue(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="recurring_order_cancelled_by_stop", target_id=self.klaar.pk)
            .exists()
        )

    def test_vastliggende_gaat_door(self) -> None:
        self.klaar.delete()
        vast = self._klaarstaand(date(2026, 5, 7))
        stop_schedule(self.schedule, actor_user=self.user, annuleer_klaarstaande=True)
        vast.refresh_from_db()
        self.assertEqual(vast.status, "processing")

    def test_extra_in_de_bestelling_vervalt_mee(self) -> None:
        with patch(_ENQUEUE_EXTRA):
            self._voeg_toe(self.croissant, 1)
        stop_schedule(self.schedule, actor_user=self.user, annuleer_klaarstaande=True)
        self.assertFalse(
            ScheduleExtraLine.objects.for_tenant(self.tenant)
            .filter(schedule=self.schedule)
            .exists()
        )

    def test_geen_mail_per_order(self) -> None:
        with patch("orders.services._order_status_email.enqueue_order_cancelled") as mail:
            annuleer_klaarstaande_bij_stop(self.schedule, self.user)
        mail.assert_not_called()

    def test_indeling_vervalt_en_gaat_door(self) -> None:
        vast = self._klaarstaand(date(2026, 5, 7))
        vervalt, gaat_door = klaarstaande_bij_stop(self.schedule)
        self.assertEqual(vervalt, [self.klaar])
        self.assertEqual(gaat_door, [vast])


class StopBackofficeTests(_ExtraInOrderBase):
    def test_zonder_bevestiging_blijft_de_klaarstaande_staan(self) -> None:
        # Backoffice: geen stop-bevestiging, geen mail aan de klant (koude blik bevinding 3).
        stop_schedule(self.schedule, actor_user=self.user)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "processing")


class StopPreviewTests(_ExtraInOrderBase):
    def test_voor_de_cutoff(self) -> None:
        preview = stop_preview(self.schedule)
        self.assertEqual(
            [k["order_number"] for k in preview["vervalt"]], [self.klaar.order_number or ""]
        )
        self.assertEqual(preview["gaat_door"], [])
        self.assertEqual(preview["laatste_tekst"], "")

    def test_na_de_cutoff(self) -> None:
        self.klaar.delete()
        self._klaarstaand(date(2026, 5, 7))
        preview = stop_preview(self.schedule)
        self.assertEqual(preview["vervalt"], [])
        self.assertEqual(preview["gaat_door"][0]["datum_tekst"], "Donderdag 07 mei")
        self.assertEqual(preview["gaat_door"][0]["wijzigen_tot_tekst"], "dinsdag 05 mei, 18:00")
        self.assertEqual(preview["laatste_tekst"], "donderdag 07 mei")
        self.assertEqual(preview["gaat_door"][0]["datum_zin"], "donderdag 07 mei")

    def test_na_de_cutoff_dagen_in_de_taal_van_de_klant(self) -> None:
        # 61T015: dagen in de stop-bevestiging volgen de actieve taal; NL hierboven ongewijzigd.
        self.klaar.delete()
        self._klaarstaand(date(2026, 5, 7))
        with translation.override("de"):
            preview = stop_preview(self.schedule)
        kaart = preview["gaat_door"][0]
        self.assertEqual(kaart["datum_zin"], "Donnerstag, 7. Mai")
        self.assertEqual(kaart["wijzigen_tot_tekst"], "Dienstag, 5. Mai, 18:00")
        self.assertEqual(preview["laatste_tekst"], "Donnerstag, 7. Mai")
        with translation.override("fr"):
            self.assertEqual(stop_preview(self.schedule)["laatste_tekst"], "jeudi 7 mai")


ENDPOINT = api_tests.ENDPOINT


class StopPreviewApiTests(api_tests.ExtraInKlaarstaandeBestellingApiTests):
    def test_eigenaar_krijgt_de_preview(self) -> None:
        response = self.klant_client.get(f"{ENDPOINT}{self.schedule.id}/stop-preview/")
        self.assertEqual(response.status_code, 200, response.content)
        body = json.loads(response.content)
        self.assertEqual(len(body["vervalt"]), 1)
        self.assertEqual(body["gaat_door"], [])

    def test_ander_schedule_geeft_404(self) -> None:
        from customers.models import Customer
        from recurring_orders.models import OrderSchedule

        ander = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=Customer.objects.create(tenant=self.tenant, name="Iemand anders"),
            frequency="weekly",
            start_date=date(2026, 5, 15),
            next_run_date=date(2026, 5, 15),
            created_by_tenant=True,
        )
        response = self.klant_client.get(f"{ENDPOINT}{ander.id}/stop-preview/")
        self.assertEqual(response.status_code, 404)

    def test_klant_stopt_en_de_klaarstaande_vervalt(self) -> None:
        response = self.klant_client.post(f"{ENDPOINT}{self.schedule.id}/stop/")
        self.assertEqual(response.status_code, 200, response.content)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "cancelled")
