"""De klik doet wat de bevestiging liet zien, of niets (koude blik bevinding 6, 29 sep 2026).

De bevestiging stuurt mee wat hij toonde: bij Sla over de datum, bij Stoppen de
bestelnummers die vervallen. Is dat intussen anders (cutoff verstreken), dan weigert de
server en verandert er niets. FIXED_NOW woensdag 6 mei 2026 12:00, klaarstaande
bestelling voor vrijdag 8 mei, cutoff om 18:00.
"""

from __future__ import annotations

from datetime import date, datetime
from unittest.mock import patch

from django.utils import timezone

from recurring_orders import tests_api_extra_lines as api_tests
from recurring_orders.services.create import skip_next_run, stop_schedule
from recurring_orders.services.levering import LeveringVeranderdError
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

NA_CUTOFF = timezone.make_aware(datetime(2026, 5, 6, 18, 1))


class VeranderdServiceTests(_ExtraInOrderBase):
    def test_sla_over_met_verouderde_datum_weigert(self) -> None:
        with (
            patch("django.utils.timezone.now", return_value=NA_CUTOFF),
            patch("recurring_orders.services.create.enqueue"),
            self.assertRaises(LeveringVeranderdError),
        ):
            skip_next_run(self.schedule, actor_user=self.user, verwacht_datum=date(2026, 5, 8))
        self.klaar.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(self.klaar.status, "processing")
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 15))

    def test_sla_over_met_kloppende_datum_gaat_door(self) -> None:
        with patch("recurring_orders.services.create.enqueue"):
            skip_next_run(self.schedule, actor_user=self.user, verwacht_datum=date(2026, 5, 8))
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "cancelled")

    def test_stoppen_met_verouderde_lijst_weigert(self) -> None:
        with (
            patch("django.utils.timezone.now", return_value=NA_CUTOFF),
            self.assertRaises(LeveringVeranderdError),
        ):
            stop_schedule(
                self.schedule,
                actor_user=self.user,
                annuleer_klaarstaande=True,
                verwacht_vervalt=[self.klaar.order_number or ""],
            )
        self.schedule.refresh_from_db()
        self.assertTrue(self.schedule.is_active)


class VeranderdApiTests(api_tests.ExtraInKlaarstaandeBestellingApiTests):
    def test_sla_over_na_de_cutoff_geeft_409(self) -> None:
        with patch("django.utils.timezone.now", return_value=NA_CUTOFF):
            response = self.klant_client.post(
                f"{api_tests.ENDPOINT}{self.schedule.id}/skip-next-run/",
                data='{"datum": "2026-05-08"}',
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 409, response.content)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "processing")

    def test_stoppen_na_de_cutoff_geeft_409(self) -> None:
        with patch("django.utils.timezone.now", return_value=NA_CUTOFF):
            response = self.klant_client.post(
                f"{api_tests.ENDPOINT}{self.schedule.id}/stop/",
                data='{"vervalt": ["%s"]}' % (self.klaar.order_number or ""),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 409, response.content)
        self.schedule.refresh_from_db()
        self.assertTrue(self.schedule.is_active)


class PauzeVeranderdTests(_ExtraInOrderBase):
    """Koude blik ronde 2, bevinding 4: Pauzeer krijgt dezelfde grendel als Sla over en Stoppen."""

    def test_pauze_met_verouderde_lijst_weigert(self) -> None:
        from recurring_orders.services.create import pause_schedule

        with (
            patch("django.utils.timezone.now", return_value=NA_CUTOFF),
            patch("recurring_orders.services.create.enqueue"),
            self.assertRaises(LeveringVeranderdError),
        ):
            pause_schedule(
                self.schedule,
                until_date=date(2026, 5, 23),
                actor_user=self.user,
                verwacht_vervalt=[self.klaar.order_number or ""],
            )
        self.schedule.refresh_from_db()
        self.assertIsNone(self.schedule.paused_until)

    def test_pauze_met_kloppende_lijst_gaat_door(self) -> None:
        from recurring_orders.services.create import pause_schedule

        with patch("recurring_orders.services.create.enqueue"):
            pause_schedule(
                self.schedule,
                until_date=date(2026, 5, 23),
                actor_user=self.user,
                verwacht_vervalt=[self.klaar.order_number or ""],
            )
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "cancelled")


class PauzeVeranderdApiTests(api_tests.ExtraInKlaarstaandeBestellingApiTests):
    def test_pauze_na_de_cutoff_geeft_409(self) -> None:
        with patch("django.utils.timezone.now", return_value=NA_CUTOFF):
            response = self.klant_client.post(
                f"{api_tests.ENDPOINT}{self.schedule.id}/pause/",
                data='{"until_date": "2026-05-23", "vervalt": ["%s"]}'
                % (self.klaar.order_number or ""),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 409, response.content)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "processing")
