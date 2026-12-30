"""Ritmewissel: wat klaarstaat blijft, het nieuwe ritme begint daarna (keuze 3 okt, 1a).

Plus 2a (nieuw afhaalpunt op de nieuwe dag getoetst) en 3a (mail zegt dat de klaarstaande
bestelling gewoon doorgaat). Fixtures uit `tests_services_extra_in_order`: woensdag 6 mei
2026, wekelijks op vrijdag, klaarstaande bestelling #K op vrijdag 8 mei, volgende keer 15 mei.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from notifications.email_queue._renderers_recurring import render_recurring_schedule_changed
from orders.models import PickupLocation
from recurring_orders.models import OrderSchedule
from recurring_orders.services.ritme_start import (
    GeenStartdagError,
    eerste_dag_nieuw_ritme,
    laatste_klaarstaande_dag,
)
from recurring_orders.services.template_edit import InvalidFrequencyConfigError
from recurring_orders.services.vaste_bestelling_mail import wijzig_mail_context_ids
from recurring_orders.services.vaste_bestelling_wijzig import (
    Ritme,
    WijzigUitkomst,
    wijzig_vaste_bestelling,
)
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class _Base(_ExtraInOrderBase):
    def _wijzig(self, **kwargs: Any) -> WijzigUitkomst:
        kwargs.setdefault("actor_user", self.user)
        return wijzig_vaste_bestelling(self.schedule, **kwargs)

    def _next_run(self) -> date:
        return OrderSchedule.objects.get(pk=self.schedule.pk).next_run_date


class RitmewisselTests(_Base):
    def test_gekozen_dag_wordt_de_eerste_keer_en_k_blijft(self) -> None:
        self._wijzig(ritme=Ritme("specific_weekdays", weekday_mask=[3]), datum=date(2026, 5, 14))

        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.pickup_date, date(2026, 5, 8))
        self.assertEqual(self._next_run(), date(2026, 5, 14))

    def test_zonder_keuze_begint_het_ritme_na_k(self) -> None:
        self._wijzig(ritme=Ritme("biweekly"))

        self.assertEqual(self._next_run(), date(2026, 5, 22))
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.pickup_date, date(2026, 5, 8))

    def test_zonder_klaarstaande_blijft_de_geplande_keer(self) -> None:
        self.klaar.delete()
        self._wijzig(ritme=Ritme("biweekly"))
        self.assertEqual(self._next_run(), date(2026, 5, 15))

    def test_gesloten_dag_schuift_door(self) -> None:
        # Afhaalpunt alleen op vrijdag open (ISO 5); interval van 3 dagen vanaf 8 mei.
        PickupLocation.objects.filter(pk=self.location.pk).update(open_days=[5])
        dag = eerste_dag_nieuw_ritme(self.schedule, "custom_interval", [], 3)
        self.assertEqual(dag.isoweekday(), 5)
        self.assertGreater(dag, date(2026, 5, 8))

    def test_gekozen_dag_voor_k_weigert(self) -> None:
        with self.assertRaises(InvalidFrequencyConfigError):
            self._wijzig(ritme=Ritme("biweekly"), datum=date(2026, 5, 7))
        with self.assertRaises(GeenStartdagError):
            eerste_dag_nieuw_ritme(self.schedule, "weekly", [], None, gekozen=date(2026, 5, 8))

    def test_laatste_klaarstaande_dag(self) -> None:
        self.assertEqual(laatste_klaarstaande_dag(self.schedule), date(2026, 5, 8))


class AfhaalpuntOpNieuweDagTests(_Base):
    """2a: het nieuwe punt is dicht op de oude volgende keer, maar open op de gekozen dag."""

    def test_punt_alleen_donderdag_met_donderdag(self) -> None:
        donderdag = PickupLocation.objects.create(
            tenant=self.tenant, name="Donderdagmarkt", address="Markt 1", open_days=[4]
        )

        self._wijzig(locatie=donderdag, datum=date(2026, 5, 14))

        schedule = OrderSchedule.objects.get(pk=self.schedule.pk)
        assert schedule.template is not None
        self.assertEqual(schedule.template.pickup_location_id, donderdag.pk)
        self.assertEqual(schedule.next_run_date, date(2026, 5, 14))


class DoorgaandeBestellingInDeMailTests(_Base):
    """3a: bij alleen een ritmewissel zegt de mail dat #K gewoon doorgaat."""

    def test_mail_noemt_k(self) -> None:
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        uitkomst = self._wijzig(ritme=Ritme("specific_weekdays", weekday_mask=[3]))

        ids = wijzig_mail_context_ids(uitkomst, door_bakkerij=True)
        self.assertEqual(ids["doorgaand_ids"], [self.klaar.pk])
        _s, html, _p, _f = render_recurring_schedule_changed(self.tenant.id, ids)
        self.assertIn("blijft gewoon staan. Het nieuwe ritme begint daarna.", html)
        self.assertIn("vrijdag 08 mei", html)


class RondeVierTests(_Base):
    """Koude blik ronde 4 op de ritmeregel."""

    def test_pauze_niet_binnen_de_pauze_landen(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(paused_until=date(2026, 5, 31))
        self.schedule.refresh_from_db()

        self._wijzig(ritme=Ritme("biweekly"))

        self.assertGreater(self._next_run(), date(2026, 5, 31))
        with self.assertRaises(InvalidFrequencyConfigError):
            self._wijzig(ritme=Ritme("weekly"), datum=date(2026, 5, 29))

    def test_gewone_datum_in_de_pauze_weigert(self) -> None:
        from recurring_orders.services.template_edit import DateNotBookableError

        OrderSchedule.objects.filter(pk=self.schedule.pk).update(paused_until=date(2026, 5, 31))
        self.schedule.refresh_from_db()
        with self.assertRaises(DateNotBookableError):
            self._wijzig(datum=date(2026, 5, 22))

    def test_gekozen_dag_krijgt_de_capaciteitscheck(self) -> None:
        from recurring_orders.services.template_edit import CapacityExceededError

        self.brood.daily_capacity = 1
        self.brood.save(update_fields=["daily_capacity"])
        with self.assertRaises(CapacityExceededError):
            self._wijzig(
                ritme=Ritme("specific_weekdays", weekday_mask=[3]), datum=date(2026, 5, 14)
            )

    def test_verzette_bestelling_met_oude_ritmedag_telt_mee(self) -> None:
        from orders.models import Order
        from recurring_orders.models import ScheduleOrderLink

        # Ritmedag vrijdag 1 mei (voorbij), verzet naar dinsdag 12 mei.
        Order.objects.filter(pk=self.klaar.pk).update(pickup_date=date(2026, 5, 12))
        ScheduleOrderLink.objects.filter(order=self.klaar).update(run_date=date(2026, 5, 1))

        self._wijzig(ritme=Ritme("specific_weekdays", weekday_mask=[0]))

        self.assertGreater(self._next_run(), date(2026, 5, 12))

    def test_dag_van_een_overgeslagen_bestelling_is_bezet(self) -> None:
        self.klaar.status = "cancelled"
        self.klaar.save(update_fields=["status"])
        with self.assertRaises(InvalidFrequencyConfigError):
            self._wijzig(ritme=Ritme("biweekly"), datum=date(2026, 5, 8))

    def test_aangeraakte_dag_gelijk_aan_de_oude_telt_als_keuze(self) -> None:
        self._wijzig(ritme=Ritme("biweekly"), datum=date(2026, 5, 15))
        self.assertEqual(self._next_run(), date(2026, 5, 15))

    def test_mail_bij_twee_klaarstaande_bestellingen(self) -> None:
        tweede = self._klaarstaand(date(2026, 5, 15))
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        uitkomst = self._wijzig(ritme=Ritme("biweekly"))

        ids = wijzig_mail_context_ids(uitkomst, door_bakkerij=True)
        self.assertEqual(ids["doorgaand_ids"], [self.klaar.pk, tweede.pk])
        _s, html, _p, _f = render_recurring_schedule_changed(self.tenant.id, ids)
        self.assertIn("blijven gewoon staan. Het nieuwe ritme begint na", html)
        self.assertIn("vrijdag 15 mei", html)
        self.assertEqual(self._next_run(), date(2026, 5, 29))

    def test_standaardstart_respecteert_de_besteltijd(self) -> None:
        self.klaar.delete()
        # Woensdag 6 mei 12:00, cutoff 2 dagen: donderdag 7 mei kan niet meer.
        dag = eerste_dag_nieuw_ritme(self.schedule, "specific_weekdays", [3], None)
        self.assertEqual(dag, date(2026, 5, 14))


class RondeVijfTests(_Base):
    """Koude blik ronde 5: lange pauze en de sleuteldag van een verzette bestelling."""

    def test_ritmewissel_na_een_lange_pauze(self) -> None:
        self.klaar.delete()
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            paused_until=date(2026, 7, 31), next_run_date=date(2026, 8, 7)
        )
        self.schedule.refresh_from_db()

        self._wijzig(ritme=Ritme("biweekly"))

        self.assertEqual(self._next_run(), date(2026, 8, 7))

    def test_niet_op_de_sleuteldag_van_een_verzette_bestelling(self) -> None:
        from orders.models import Order
        from recurring_orders.models import ScheduleOrderLink
        from recurring_orders.services.generate import _build_idempotency_key

        # #K hoort bij woensdag 13 mei (sleutel), is verzet naar zaterdag 9 mei.
        Order.objects.filter(pk=self.klaar.pk).update(
            pickup_date=date(2026, 5, 9),
            idempotency_key=_build_idempotency_key(self.schedule.pk, date(2026, 5, 13)),
        )
        ScheduleOrderLink.objects.filter(order=self.klaar).update(run_date=date(2026, 5, 9))

        with self.assertRaises(InvalidFrequencyConfigError):
            self._wijzig(
                ritme=Ritme("specific_weekdays", weekday_mask=[2]), datum=date(2026, 5, 13)
            )
        self._wijzig(ritme=Ritme("specific_weekdays", weekday_mask=[2]))
        self.assertEqual(self._next_run(), date(2026, 5, 20))


class AfhaalpuntZonderDagTests(_Base):
    """Afhaalpunt wisselen zonder dag, terwijl het nieuwe punt op de volgende keer dicht is."""

    def test_melding_zegt_wat_er_moet_gebeuren(self) -> None:
        from recurring_orders.services.template_edit import LocationClosedOnDateError

        donderdag = PickupLocation.objects.create(
            tenant=self.tenant, name="Donderdagmarkt", address="Markt 1", open_days=[4]
        )
        with self.assertRaisesMessage(
            LocationClosedOnDateError,
            "Donderdagmarkt is op vrijdag 15 mei dicht. Kies ook een nieuwe volgende keer",
        ):
            self._wijzig(locatie=donderdag)
