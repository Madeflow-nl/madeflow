"""De toestand van een vaste bestelling (PLAN_INCASSO_WACHTTOESTAND COMMIT_7).

Eén bron voor de klantpagina, het backoffice-overzicht, het klantdetail en de
bestellijst. Wat hier vastligt: welke combinatie van de twee velden welke
toestand is, en welke woorden erbij horen.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from recurring_orders.models import OrderSchedule
from recurring_orders.services.schedule_state import (
    STATE_AWAITING,
    STATE_RUNNING,
    STATE_STOPPED,
    schedule_actions,
    schedule_run_label,
    schedule_state,
)


class ScheduleStateTests(MadeFlowTestCase):
    """Drie toestanden, twee lezers, geen query."""

    def setUp(self) -> None:
        super().setUp()
        self.template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("8.00"),
        )
        vandaag = timezone.localdate()
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            start_date=vandaag,
            next_run_date=vandaag,
            created_by_tenant=True,
        )

    def _zet(self, *, actief: bool, wachtend: bool) -> OrderSchedule:
        self.schedule.is_active = actief
        self.schedule.awaiting_confirmation = wachtend
        return self.schedule

    def test_lopende_herhaling(self) -> None:
        toestand = schedule_state(self._zet(actief=True, wachtend=False))
        self.assertEqual(toestand.state, STATE_RUNNING)
        self.assertTrue(toestand.loopt)
        self.assertEqual(toestand.bakker_label, "Actief")

    def test_lopende_herhaling_krijgt_geen_chip_bij_de_klant(self) -> None:
        """Rust is de norm: een chip die er altijd staat vertelt niets."""
        toestand = schedule_state(self._zet(actief=True, wachtend=False))
        self.assertEqual(toestand.klant_label, "")

    def test_wachtende_aanvraag(self) -> None:
        toestand = schedule_state(self._zet(actief=False, wachtend=True))
        self.assertEqual(toestand.state, STATE_AWAITING)
        self.assertTrue(toestand.wacht)

    def test_wachtend_heeft_twee_teksten_voor_twee_lezers(self) -> None:
        """De klant moet iets doen, de bakker moet juist wachten."""
        toestand = schedule_state(self._zet(actief=False, wachtend=True))
        self.assertEqual(toestand.klant_label, "Wacht op jou")
        self.assertEqual(toestand.bakker_label, "Wacht op bevestiging")

    def test_gestopte_herhaling(self) -> None:
        toestand = schedule_state(self._zet(actief=False, wachtend=False))
        self.assertEqual(toestand.state, STATE_STOPPED)
        self.assertTrue(toestand.gestopt)
        self.assertEqual(toestand.klant_label, "Gestopt")
        self.assertEqual(toestand.bakker_label, "Gestopt")

    def test_de_onmogelijke_combinatie_struikelt_niet(self) -> None:
        """De CheckConstraint verbiedt hem, maar de functie moet blijven werken.

        Komt hij er toch, dan telt is_active: daar kijkt de cron naar, dus dat
        is wat er echt gebeurt.
        """
        toestand = schedule_state(self._zet(actief=True, wachtend=True))
        self.assertEqual(toestand.state, STATE_RUNNING)

    def test_de_functie_doet_geen_enkele_query(self) -> None:
        schedule = self._zet(actief=False, wachtend=True)
        with self.assertNumQueries(0):
            schedule_state(schedule)

    def test_de_functie_muteert_niets(self) -> None:
        """De rij in de database blijft staan zoals hij stond."""
        schedule = self._zet(actief=False, wachtend=True)
        schedule_state(schedule)
        schedule.refresh_from_db()
        self.assertTrue(schedule.is_active)
        self.assertFalse(schedule.awaiting_confirmation)


class ScheduleRunLabelTests(MadeFlowTestCase):
    """Het label bij een bestelling: quickview en lijst-API lezen dezelfde bron."""

    def setUp(self) -> None:
        super().setUp()
        template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("8.00"),
        )
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            start_date=date(2026, 6, 1),
            next_run_date=date(2026, 7, 11),
            created_by_tenant=True,
        )

    def test_lopende_herhaling_belooft_de_volgende_dag(self) -> None:
        self.assertEqual(
            schedule_run_label(self.schedule, "Wekelijks"), "Wekelijks - volgende 11-07-2026"
        )

    def test_wachtende_aanvraag_belooft_geen_datum(self) -> None:
        """Er staat nog niets klaar; een datum zou een belofte zijn."""
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True

        self.assertEqual(
            schedule_run_label(self.schedule, "Wekelijks"), "Wekelijks - wacht op bevestiging"
        )

    def test_gestopte_herhaling_heet_gestopt(self) -> None:
        self.schedule.is_active = False

        self.assertEqual(schedule_run_label(self.schedule, "Wekelijks"), "Wekelijks - gestopt")


class ScheduleActionsTests(ScheduleStateTests):
    """Welke knoppen bij welke toestand horen; één bron voor rij en paneel."""

    def _labels(self, *, actief: bool, wachtend: bool, mandaat_open: bool = False) -> list[str]:
        acties = schedule_actions(
            self._zet(actief=actief, wachtend=wachtend), mandate_pending=mandaat_open
        )
        return [a.label for a in acties]

    def test_lopend_kan_wijzigen_betaalwijze_pauzeren_en_stoppen(self) -> None:
        self.assertEqual(
            self._labels(actief=True, wachtend=False),
            ["Wijzigen", "Betaalwijze wijzigen", "Pauzeren", "Stoppen"],
        )

    def test_wachtend_kan_alleen_intrekken_niet_pauzeren(self) -> None:
        """Er loopt niets; pauzeren zou een knop zijn die niets betekent."""
        self.assertEqual(
            self._labels(actief=False, wachtend=True),
            ["Betaalwijze wijzigen", "Aanvraag intrekken"],
        )

    def test_gestopt_heeft_geen_acties(self) -> None:
        self.assertEqual(self._labels(actief=False, wachtend=False), [])

    def test_open_machtiging_voegt_mail_opnieuw_sturen_toe(self) -> None:
        """Hangt aan de machtiging, niet aan de toestand: ook bij een lopende afspraak."""
        self.assertIn(
            "Mail opnieuw sturen", self._labels(actief=True, wachtend=False, mandaat_open=True)
        )
        self.assertIn(
            "Mail opnieuw sturen", self._labels(actief=False, wachtend=True, mandaat_open=True)
        )
        self.assertNotIn(
            "Mail opnieuw sturen", self._labels(actief=False, wachtend=False, mandaat_open=True)
        )

    def test_alleen_stoppen_en_intrekken_zijn_rood(self) -> None:
        for actief, wachtend in ((True, False), (False, True)):
            acties = schedule_actions(
                self._zet(actief=actief, wachtend=wachtend), mandate_pending=False
            )
            rood = [a.label for a in acties if a.danger]
            self.assertEqual(rood, [acties[-1].label])
            self.assertEqual(acties[-1].key, "stop")
