"""Verzette bestellingen en de pauze-preview (koude blik ronde 3, bevindingen 4 en 5).

De knoppen rekenen op de echte leverdag, niet op de ritmedag waar de bestelling voor
gemaakt is. FIXED_NOW woensdag 6 mei 2026 12:00, cutoff 18:00 + 2 dagen, `next_run_date`
15 mei. De standaard-klaarstaande van 8 mei wordt per test weggehaald of verzet.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

from orders.models import Order
from recurring_orders.models import OrderSchedule
from recurring_orders.services.create import pause_schedule, skip_next_run
from recurring_orders.services.levering_preview import pauze_preview
from recurring_orders.services.stop_levering import annuleer_klaarstaande_bij_stop
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class PauzeNaHetVensterTests(_ExtraInOrderBase):
    def test_klaarstaande_na_de_pauze_staat_in_de_bevestiging(self) -> None:
        # Pauze tot en met zaterdag 9 mei; de bestelling van vrijdag 8 mei valt erin,
        # die van donderdag 14 mei (al klaar) erna: die gaat door en is de volgende.
        self.klaar.delete()
        na = self._klaarstaand(date(2026, 5, 14))
        preview = pauze_preview(self.schedule, date(2026, 5, 9))
        self.assertEqual([k["order_number"] for k in preview["gaat_door"]], [na.order_number or ""])
        self.assertEqual(preview["eerstvolgende_tekst"], "donderdag 14 mei")
        self.assertTrue(preview["gaat_door"][0]["na_pauze"])


class VerzetTests(_ExtraInOrderBase):
    def _verzet(self, order: Order, naar: date) -> None:
        Order.objects.filter(pk=order.pk).update(pickup_date=naar)
        order.refresh_from_db()

    def test_pauze_laat_een_naar_na_de_pauze_verzette_bestelling_staan(self) -> None:
        # Ritmedag 8 mei, verzet naar 14 mei; pauze tot en met 10 mei raakt hem niet.
        self._verzet(self.klaar, date(2026, 5, 14))
        preview = pauze_preview(self.schedule, date(2026, 5, 10))
        self.assertEqual(preview["vervalt"], [])
        with patch("recurring_orders.services.create.enqueue"):
            pause_schedule(self.schedule, until_date=date(2026, 5, 10), actor_user=self.user)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "processing")

    def test_stoppen_ziet_een_bestelling_met_ritmedag_in_het_verleden(self) -> None:
        # Ritmedag 5 mei (gisteren), verzet naar 8 mei: staat nog klaar.
        from recurring_orders.models import ScheduleOrderLink

        ScheduleOrderLink.objects.filter(order=self.klaar).update(run_date=date(2026, 5, 5))
        annuleer_klaarstaande_bij_stop(self.schedule, self.user)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "cancelled")

    def test_sla_over_van_een_naar_de_geplande_run_verzette_bestelling(self) -> None:
        # Ritmedag 8 mei, verzet naar 15 mei (= next_run_date). Overslaan annuleert hem en
        # schuift de run door, anders maakt de generator 15 mei opnieuw.
        self._verzet(self.klaar, date(2026, 5, 15))
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=date(2026, 5, 15))
        self.schedule.refresh_from_db()
        with patch("recurring_orders.services.create.enqueue"):
            skip_next_run(self.schedule, actor_user=self.user)
        self.klaar.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(self.klaar.status, "cancelled")
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 22))


class KlaarstaandeLinksTests(_ExtraInOrderBase):
    def test_op_echte_leverdag_ook_met_ritmedag_in_het_verleden(self) -> None:
        from recurring_orders.models import ScheduleOrderLink
        from recurring_orders.services.levering import klaarstaande_links

        ScheduleOrderLink.objects.filter(order=self.klaar).update(run_date=date(2026, 5, 5))
        self.assertEqual([link.order for link in klaarstaande_links(self.schedule)], [self.klaar])

    def test_geannuleerde_telt_niet(self) -> None:
        from recurring_orders.services.levering import klaarstaande_links

        Order.objects.filter(pk=self.klaar.pk).update(status="cancelled")
        self.assertEqual(klaarstaande_links(self.schedule), [])
