"""De statuswoorden van een vaste bestelling per taal (BO04T078)."""

from __future__ import annotations

from datetime import date, timedelta

from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from recurring_orders.models import OrderSchedule
from recurring_orders.services.schedule_state import (
    bakker_status_label,
    schedule_run_label,
    schedule_state,
)

RUN = {
    "nl": (
        "Wekelijks - volgende 09-05-2026",
        "Wekelijks - gestopt",
        "Wekelijks - wacht op bevestiging",
    ),
    "en": ("Weekly - next 09-05-2026", "Weekly - stopped", "Weekly - awaiting confirmation"),
    "de": (
        "Wöchentlich - nächste 09-05-2026",
        "Wöchentlich - beendet",
        "Wöchentlich - wartet auf Bestätigung",
    ),
    "fr": (
        "Chaque semaine - prochaine 09-05-2026",
        "Chaque semaine - arrêtée",
        "Chaque semaine - en attente de confirmation",
    ),
}
STATUS = {
    "nl": ("Actief", "Gepauzeerd tot", "Wacht op bevestiging", "Gestopt"),
    "en": ("Active", "Paused until", "Awaiting confirmation", "Stopped"),
    "de": ("Aktiv", "Pausiert bis", "Wartet auf Bestätigung", "Beendet"),
    "fr": ("Active", "En pause jusqu’au", "En attente de confirmation", "Arrêtée"),
}


class StatusTaalServiceTests(MadeFlowTestCase):
    def schedule(self, **velden: object) -> OrderSchedule:
        voorbeeld = OrderSchedule(
            tenant=self.tenant,
            customer=self.customer,
            frequency="weekly",
            start_date=date(2026, 5, 1),
            next_run_date=date(2026, 5, 9),
        )
        for naam, waarde in velden.items():
            setattr(voorbeeld, naam, waarde)
        return voorbeeld

    def test_status_en_ritme_per_taal(self) -> None:
        pauze = timezone.localdate() + timedelta(days=5)
        for taal in RUN:
            with translation.override(taal):
                ritme = {
                    "nl": "Wekelijks",
                    "en": "Weekly",
                    "de": "Wöchentlich",
                    "fr": "Chaque semaine",
                }[taal]
                lopend = self.schedule(is_active=True)
                wacht = self.schedule(is_active=False, awaiting_confirmation=True)
                stop = self.schedule(is_active=False, awaiting_confirmation=False)
                with self.subTest(taal=taal):
                    self.assertEqual(
                        [schedule_run_label(s, ritme) for s in (lopend, stop, wacht)],
                        list(RUN[taal]),
                    )
                    self.assertEqual(bakker_status_label(schedule_state(lopend)), STATUS[taal][0])
                    self.assertEqual(bakker_status_label(schedule_state(wacht)), STATUS[taal][2])
                    self.assertEqual(bakker_status_label(schedule_state(stop)), STATUS[taal][3])
                    pauzeer = self.schedule(is_active=True, paused_until=pauze)
                    self.assertTrue(
                        bakker_status_label(schedule_state(pauzeer)).startswith(STATUS[taal][1])
                    )
