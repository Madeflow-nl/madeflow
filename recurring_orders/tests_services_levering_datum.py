"""Eén levering naar een andere dag (PLAN_LEVERING_ANDERE_DAG COMMIT_3).

`_ExtraInOrderBase`: wekelijks 2x Brood vanaf vr 15 mei, klaarstaand vr 8 mei (te wijzigen tot
wo 6 mei 18:00; klok wo 6 mei 12:00, besteltijd 2 dagen).
"""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest.mock import patch

from announcements.models import Announcement
from core.models import ActivityLog
from customers.models import Customer
from orders.models import Order, PickupLocation
from recurring_orders.models import (
    FREQUENCY_SPECIFIC_WEEKDAYS,
    SOORT_AFWIJKEND,
    SOORT_OVERSLAAN,
    OrderSchedule,
    ScheduleExtraLine,
    ScheduleRunException,
)
from recurring_orders.services import generate_due_order
from recurring_orders.services.levering_datum import NieuweDagError, komt_uit_op, toets_nieuwe_datum
from recurring_orders.services.levering_scope import (
    GeenLeveringError,
    LeveringVastError,
    wijzig_alleen_deze,
)
from recurring_orders.services.template_edit import InactiveScheduleError
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

DO_7 = date(2026, 5, 7)
VR_8 = date(2026, 5, 8)
DI_12 = date(2026, 5, 12)
DO_14 = date(2026, 5, 14)
VR_15 = date(2026, 5, 15)
DO_21 = date(2026, 5, 21)
VR_22 = date(2026, 5, 22)
VR_29 = date(2026, 5, 29)


class _DatumBase(_ExtraInOrderBase):
    def _verzet(self, van: date, naar: date | None) -> Any:
        with (
            patch("recurring_orders.services.generate.enqueue") as self.mail,
            patch("notifications.services.send_pickup_date_changed"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return wijzig_alleen_deze(
                self.schedule, van, actie="datum", nieuwe_datum=naar, actor_user=self.user
            )

    def _dicht(self, *dagen: date, locatie: PickupLocation | None = None) -> None:
        sluiting = Announcement.objects.create(
            tenant=self.tenant,
            title="Dicht",
            body="",
            start_date=dagen[0],
            end_date=dagen[-1],
            blocks_orders=True,
            is_active=True,
        )
        if locatie is not None:
            sluiting.pickup_locations.set([locatie])

    def _weigert(
        self, van: date, naar: date | None, tekst: str, fout: Any = NieuweDagError
    ) -> None:
        voor = list(Order.objects.order_by("pk").values_list("pk", "pickup_date", "status"))
        with self.assertRaisesRegex(fout, tekst):
            self._verzet(van, naar)
        self.assertEqual(
            list(Order.objects.order_by("pk").values_list("pk", "pickup_date", "status")), voor
        )
        self.assertFalse(
            ActivityLog.objects.filter(action="recurring_levering_alleen_deze").exists()
        )

    def _uitzondering(self, dag: date, soort: str, aantal: int = 0) -> None:
        regel = {"product_id": self.brood.pk, "quantity": aantal, "selected_options": []}
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=dag,
            soort=soort,
            regels=[{**regel, "custom_text": None}] if aantal else [],
            created_by_actor="customer",
        )

    def _capaciteit(self, aantal: int) -> None:
        self.brood.daily_capacity = aantal
        self.brood.save(update_fields=["daily_capacity"])


class GeplandVerzettenTests(_DatumBase):
    """`verzet_geplande`, via de deur `wijzig_alleen_deze`."""

    def test_gepland_maakt_de_bestelling_nu_op_de_nieuwe_dag(self) -> None:
        uitkomst = self._verzet(VR_22, DO_21)
        order = uitkomst.order
        self.assertEqual((order.pickup_date, uitkomst.soort), (DO_21, "gepland"))
        self.assertEqual(
            [(r.product_id, r.quantity) for r in order.lines.all()], [(self.brood.pk, 2)]
        )
        self.assertEqual(order.schedule_link.run_date, VR_22)
        self.assertEqual(self.mail.call_count, 1)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, VR_15)
        log = ActivityLog.objects.get(action="recurring_levering_alleen_deze")
        self.assertEqual(
            (log.changes["actie"], log.changes["nieuwe_datum"]), ("datum", "2026-05-21")
        )

    def test_volgende_keer_schuift_meteen_door_en_cron_maakt_niets_dubbel(self) -> None:
        self._verzet(VR_15, DO_14)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, VR_22)
        with patch("recurring_orders.services.generate.enqueue"):
            order = generate_due_order(self.schedule)
        assert order is not None
        self.assertEqual(order.pickup_date, VR_22)
        self.assertFalse(Order.objects.filter(pickup_date=VR_15).exists())

    def test_cron_slaat_een_later_verzette_ritmedag_over(self) -> None:
        self._verzet(VR_22, DO_21)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=VR_22)
        self.schedule.refresh_from_db()
        self.assertIsNone(generate_due_order(self.schedule))
        self.assertEqual(self.schedule.next_run_date, VR_29)

    def test_tweede_klik_geeft_dezelfde_bestelling_zonder_mail(self) -> None:
        eerste = self._verzet(VR_22, DO_21).order
        self.assertEqual(self._verzet(VR_22, DO_21).order, eerste)
        self.assertEqual(self.mail.call_count, 0)
        self.assertEqual(Order.objects.filter(pickup_date=DO_21).count(), 1)

    def test_gesloten_ritmedag_mag(self) -> None:
        self._dicht(VR_22)
        self.assertEqual(self._verzet(VR_22, DO_21).order.pickup_date, DO_21)

    def test_gesloten_ritmedag_waar_de_cron_al_voorbij_schoof_mag(self) -> None:
        self._dicht(VR_15, VR_22)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=VR_29)
        self.assertEqual(self._verzet(VR_15, DO_14).order.pickup_date, DO_14)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, VR_29)

    def test_dichte_dag_buiten_het_ritme_is_geen_levering(self) -> None:
        self._dicht(DI_12, VR_22)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=VR_29)
        self._weigert(date(2026, 5, 13), DO_14, "geen levering", GeenLeveringError)

    def test_komt_uit_op_volgt_het_ritme(self) -> None:
        self.assertTrue(komt_uit_op(self.schedule, VR_15, VR_29))
        self.assertFalse(komt_uit_op(self.schedule, DO_14, VR_29))

    def test_open_dag_voor_de_volgende_keer_is_geen_levering(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=VR_29)
        self._weigert(VR_15, DO_14, "geen levering", GeenLeveringError)

    def test_overgeslagen_dag_is_geen_levering(self) -> None:
        self._uitzondering(VR_22, SOORT_OVERSLAAN)
        self._weigert(VR_22, DO_21, "geen levering", GeenLeveringError)

    def test_vervallen_bestelling_van_die_ritmedag_weigert(self) -> None:
        order = self._klaarstaand(VR_22)
        Order.objects.filter(pk=order.pk).update(status="cancelled")
        self._weigert(VR_22, DO_21, "niet meer te verzetten", GeenLeveringError)

    def test_eenmalig_andere_regels_gaan_mee(self) -> None:
        self._uitzondering(VR_22, SOORT_AFWIJKEND, 5)
        self.assertEqual([r.quantity for r in self._verzet(VR_22, DO_21).order.lines.all()], [5])

    def test_eenmalig_meer_dat_niet_past_weigert_alles(self) -> None:
        self._uitzondering(VR_22, SOORT_AFWIJKEND, 5)
        self._capaciteit(3)
        self._weigert(VR_22, DO_21, "past je bestelling er niet meer bij")
        self.assertIsNone(ScheduleRunException.objects.get().toegepast_op_order)

    def test_extra_van_een_eerdere_levering_blijft_staan(self) -> None:
        extra = ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.croissant,
            quantity=1,
            created_by_actor="customer",
        )
        self.assertEqual(self._verzet(VR_22, DO_21).order.lines.count(), 1)
        extra.refresh_from_db()
        self.assertIsNone(extra.consumed_at)
        self.assertEqual(self._verzet(VR_15, DO_14).order.lines.count(), 2)


class NieuweDagTests(_DatumBase):
    """Wat er mis kan zijn aan de nieuwe dag; telt voor gepland en klaarstaand."""

    def test_vorm_van_de_datum(self) -> None:
        self.assertEqual(toets_nieuwe_datum(VR_22, DO_21), DO_21)
        self._weigert(VR_22, None, "na vandaag")
        self._weigert(VR_22, date(2026, 5, 6), "na vandaag")
        self._weigert(VR_22, VR_22, "andere dag dan")

    def test_dicht_tenantbreed(self) -> None:
        self._dicht(DO_21)
        self._weigert(VR_22, DO_21, "donderdag 21 mei zijn we dicht")

    def test_dicht_op_dit_afhaalpunt(self) -> None:
        self._dicht(DO_21, locatie=self.location)
        self._weigert(VR_22, DO_21, "zijn we dicht")

    def test_weekdag_dicht_en_extra_open_dag_open(self) -> None:
        self.location.open_days = [5]
        self.location.save(update_fields=["open_days"])
        self._weigert(VR_22, DO_21, "zijn we dicht")
        self.location.extra_open_days = {"2026-05-21": {"from": "09:00", "until": "12:00"}}
        self.location.save(update_fields=["extra_open_days"])
        self.assertEqual(self._verzet(VR_22, DO_21).order.pickup_date, DO_21)

    def test_besteltijd_voorbij(self) -> None:
        self._weigert(VR_22, DO_7, "kun je nu niet bestellen")

    def test_verder_dan_het_bestelvenster(self) -> None:
        self._weigert(VR_22, date(2027, 5, 20), "kun je nu niet bestellen")

    def test_dag_met_klaarstaande_levering(self) -> None:
        self._weigert(VR_22, VR_8, "al een bestelling")

    def test_andere_geplande_ritmedag(self) -> None:
        self._weigert(VR_22, VR_29, "al een bestelling")
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency=FREQUENCY_SPECIFIC_WEEKDAYS, weekday_mask=[1, 4]
        )
        self._weigert(VR_22, date(2026, 5, 19), "al een bestelling")

    def test_pauze(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            paused_until=DO_14, next_run_date=VR_22
        )
        self._weigert(VR_22, DI_12, "op pauze")

    def test_dag_vol(self) -> None:
        self.brood.daily_capacity = 1
        self.brood.save(update_fields=["daily_capacity"])
        self._weigert(VR_22, DO_21, "Brood")
        self._weigert(VR_8, DI_12, "Brood")


class KlaarstaandVerzettenTests(_DatumBase):
    """`verzet_klaarstaande`, via de deur `wijzig_alleen_deze`."""

    def test_bestelling_verhuist_en_het_ritme_blijft(self) -> None:
        uitkomst = self._verzet(VR_8, DI_12)
        self.klaar.refresh_from_db()
        self.assertEqual((uitkomst.soort, self.klaar.pickup_date), ("klaarstaand", DI_12))
        self.assertEqual(self.klaar.schedule_link.run_date, VR_8)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, VR_15)
        self._verzet(DI_12, VR_8)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.pickup_date, VR_8)

    def test_geplande_ritmedag_als_doel_weigert(self) -> None:
        self._weigert(VR_8, VR_15, "al een bestelling")

    def test_dichte_dag_weigert(self) -> None:
        self._dicht(DI_12)
        self._weigert(VR_8, DI_12, "zijn we dicht")

    def test_vast_of_betaald_weigert(self) -> None:
        with patch("recurring_orders.services.levering.al_betaald", return_value=True):
            self._weigert(VR_8, DI_12, "al betaald", LeveringVastError)
        self.klaar.delete()
        self._klaarstaand(DO_7)
        self._weigert(DO_7, DI_12, "ligt al vast", LeveringVastError)


class MisbruikTests(_DatumBase):
    def test_niet_lopend_weigert(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(is_active=False)
        self._weigert(VR_22, DO_21, "loopt niet", InactiveScheduleError)

    def test_andere_tenant_weigert(self) -> None:
        self.schedule.tenant = self.other_tenant
        self._weigert(VR_22, DO_21, "", OrderSchedule.DoesNotExist)

    def test_levering_van_een_andere_klant_blijft_buiten_schot(self) -> None:
        ander = Customer.objects.create(tenant=self.tenant, name="Ander", email="ander@test.nl")
        vreemd = self._order(DI_12, customer=ander)
        self._weigert(DI_12, DO_14, "geen levering", GeenLeveringError)
        vreemd.refresh_from_db()
        self.assertEqual(vreemd.pickup_date, DI_12)


class CronNaVerzettenTests(_DatumBase):
    """Koude blik /merge: een dichte ritmedag die al verzet is, geeft geen sluitingsmail."""

    def test_verzette_dichte_ritmedag_schuift_stil_door(self) -> None:
        from io import StringIO

        from django.core.management import call_command

        from recurring_orders.models import SOORT_AFWIJKEND

        self._dicht(VR_22)
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=VR_22,
            soort=SOORT_AFWIJKEND,
            regels=[
                {
                    "product_id": self.brood.pk,
                    "quantity": 5,
                    "selected_options": [],
                    "custom_text": None,
                }
            ],
            created_by_actor="customer",
        )
        order = self._verzet(VR_22, DO_21).order
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=VR_22)
        # Klok wo 6 mei: met 20 dagen vooruit is vr 22 mei aan de beurt voor de cron.
        self.tenant.recurring_order_advance_days = 20
        self.tenant.save(update_fields=["recurring_order_advance_days"])
        with (
            patch("recurring_orders.services.closure_shift.enqueue") as sluitingsmail,
            patch("recurring_orders.services.generate.enqueue"),
        ):
            call_command("generate_recurring_orders", stdout=StringIO())
        sluitingsmail.assert_not_called()
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, VR_29)
        self.assertEqual(ScheduleRunException.objects.get().toegepast_op_order, order)
        self.assertEqual(Order.objects.filter(pickup_date=DO_21).count(), 1)
