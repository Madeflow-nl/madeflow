"""Online betaalde klaarstaande bestellingen vervallen nooit (koude blik ronde 2, bevinding 2).

Annuleren zonder terugbetaling laat het geld staan. Stoppen, Sla over en Pauzeer laten een
Mollie-order daarom doorgaan, en de bevestiging zegt dat (besluit 29 sep 2026).
FIXED_NOW woensdag 6 mei 2026 12:00, klaarstaande bestelling voor vrijdag 8 mei.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from orders.models import Order
from recurring_orders.services.create import pause_schedule, skip_next_run, stop_schedule
from recurring_orders.services.levering import mag_vervallen
from recurring_orders.services.levering_preview import pauze_preview, skip_preview, stop_preview
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class OnlineBetaaldTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        from payments.models import Payment

        Order.objects.filter(pk=self.klaar.pk).update(payment_method="mollie")
        Payment.objects.create(
            order=self.klaar, mollie_payment_id="tr_betaald", status="paid", amount=Decimal("10.00")
        )
        self.klaar.refresh_from_db()

    def test_mag_niet_vervallen(self) -> None:
        self.assertFalse(mag_vervallen(self.klaar))

    def test_al_betaald_kijkt_naar_de_betaling(self) -> None:
        from payments.models import Payment
        from recurring_orders.services.levering import al_betaald

        self.assertTrue(al_betaald(self.klaar))
        Payment.objects.filter(order=self.klaar).update(status="open")
        self.klaar.refresh_from_db()
        self.assertFalse(al_betaald(self.klaar))

    def test_nog_niet_betaalde_mollie_order_mag_wel_vervallen(self) -> None:
        # Koude blik ronde 3, bevinding 7: het besluit gaat over betaalde orders.
        from payments.models import Payment

        Payment.objects.filter(order=self.klaar).update(status="open")
        self.klaar.refresh_from_db()
        self.assertTrue(mag_vervallen(self.klaar))

    def test_stoppen_laat_hem_doorgaan(self) -> None:
        preview = stop_preview(self.schedule)
        self.assertEqual(preview["vervalt"], [])
        self.assertTrue(preview["gaat_door"][0]["online_betaald"])
        stop_schedule(self.schedule, actor_user=self.user, annuleer_klaarstaande=True)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "processing")

    def test_sla_over_slaat_de_run_erna_over(self) -> None:
        preview = skip_preview(self.schedule)
        self.assertEqual(preview["soort"], "vast")
        self.assertTrue(preview["vast_betaald"])
        self.assertEqual(preview["datum_tekst"], "vrijdag 15 mei")
        with patch("recurring_orders.services.create.enqueue"):
            skip_next_run(self.schedule, actor_user=self.user)
        self.klaar.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(self.klaar.status, "processing")
        self.assertEqual(self.schedule.volgende_levering, date(2026, 5, 22))

    def test_pauzeren_laat_hem_doorgaan(self) -> None:
        preview = pauze_preview(self.schedule, date(2026, 5, 23))
        self.assertEqual(preview["vervalt"], [])
        self.assertEqual(len(preview["gaat_door"]), 1)
        with patch("recurring_orders.services.create.enqueue"):
            pause_schedule(self.schedule, until_date=date(2026, 5, 23), actor_user=self.user)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "processing")


class PauzeExtraTests(_ExtraInOrderBase):
    """Koude blik ronde 2, bevinding 3: Pauzeer schuift de extra mee, net als Sla over."""

    def test_extra_in_de_geannuleerde_bestelling_schuift_mee(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue"):
            extra = self._voeg_toe(self.croissant, 1)
        with patch("recurring_orders.services.create.enqueue"):
            pause_schedule(self.schedule, until_date=date(2026, 5, 23), actor_user=self.user)
        self.klaar.refresh_from_db()
        extra.refresh_from_db()
        self.assertEqual(self.klaar.status, "cancelled")
        self.assertIsNone(extra.consumed_at)
        self.assertIsNone(extra.consumed_order)
