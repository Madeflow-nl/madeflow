"""Gepauzeerd zichtbaar + Hervat (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_04).

FIXED_NOW woensdag 6 mei 2026 12:00. Wekelijks op vrijdag, besteltijd 2 dagen 18:00:
vrijdag 8 mei is nog bestelbaar (tot wo 6 mei 18:00).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.contrib.auth.models import User
from django.test import Client

from accounts.models import CustomerAccount
from core.models import ActivityLog, AuditLog, TenantStaff
from recurring_orders.models import OrderSchedule
from recurring_orders.services import resume_schedule
from recurring_orders.services.create import ScheduleValidationError
from recurring_orders.services.ritme_start import eerste_dag_na_hervatten
from recurring_orders.services.schedule_state import STATE_PAUSED, schedule_state
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

ENDPOINT = "/api/order-schedules/"


class _PauzeBase(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.klaar.delete()
        self._pauzeer(tot=date(2026, 5, 29), volgende=date(2026, 6, 5))

    def _pauzeer(self, *, tot: date, volgende: date) -> None:
        """Zoals `pause_schedule` het achterlaat: marker plus doorgeschoven volgende keer."""
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            paused_until=tot, next_run_date=volgende
        )
        self.schedule.refresh_from_db()


class ToestandTests(_PauzeBase):
    def test_lopende_pauze_is_gepauzeerd_met_label(self) -> None:
        toestand = schedule_state(self.schedule)
        self.assertEqual(toestand.state, STATE_PAUSED)
        self.assertTrue(toestand.gepauzeerd)
        self.assertTrue(toestand.loopt)
        self.assertEqual(toestand.klant_label, "Gepauzeerd tot 29 mei")
        self.assertEqual(toestand.bakker_label, "Gepauzeerd tot 29 mei")
        self.assertEqual(toestand.gepauzeerd_tot, date(2026, 5, 29))

    def test_voorbije_pauze_loopt_gewoon(self) -> None:
        self._pauzeer(tot=date(2026, 5, 5), volgende=date(2026, 5, 15))
        toestand = schedule_state(self.schedule)
        self.assertFalse(toestand.gepauzeerd)
        self.assertEqual(toestand.klant_label, "")

    def test_gestopt_blijft_gestopt_ook_met_pauze(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(is_active=False)
        self.schedule.refresh_from_db()
        self.assertTrue(schedule_state(self.schedule).gestopt)


class EersteDagNaHervattenTests(_PauzeBase):
    def test_eerste_ritmedag_na_vandaag(self) -> None:
        self.assertEqual(eerste_dag_na_hervatten(self.schedule), date(2026, 5, 8))

    def test_dag_die_de_pauze_annuleerde_komt_niet_terug(self) -> None:
        order = self._klaarstaand(date(2026, 5, 8))
        order.status = "cancelled"
        order.save(update_fields=["status"])
        self.assertEqual(eerste_dag_na_hervatten(self.schedule), date(2026, 5, 15))

    def test_nooit_later_dan_gepland(self) -> None:
        self._pauzeer(tot=date(2026, 5, 7), volgende=date(2026, 5, 8))
        self.assertEqual(eerste_dag_na_hervatten(self.schedule), date(2026, 5, 8))


class ResumeServiceTests(_PauzeBase):
    def test_hervat_wist_pauze_en_zet_volgende_levering_terug(self) -> None:
        resume_schedule(self.schedule, actor_user=self.user)
        self.schedule.refresh_from_db()
        self.assertIsNone(self.schedule.paused_until)
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 8))
        self.assertTrue(
            ActivityLog.objects.filter(
                action="recurring_schedule_resumed", target_id=self.schedule.pk
            ).exists()
        )
        self.assertTrue(AuditLog.objects.filter(target_id=self.schedule.pk).exists())

    def test_hervat_op_niet_gepauzeerd_weigert(self) -> None:
        self._pauzeer(tot=date(2026, 5, 5), volgende=date(2026, 5, 15))
        with self.assertRaises(ScheduleValidationError):
            resume_schedule(self.schedule)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 15))


class ResumeApiTests(_PauzeBase):
    def setUp(self) -> None:
        super().setUp()
        self.klant_user = User.objects.create_user(username="klanthervat", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        CustomerAccount.objects.filter(customer=self.customer).update(user=self.klant_user)
        self.klant = Client()
        self.klant.login(username="klanthervat", password="pw")

    def _post(self, client: Client, schedule: OrderSchedule) -> int:
        url = f"{ENDPOINT}{schedule.id}/resume/"
        return client.post(url, HTTP_HOST=self.tenant.domain).status_code

    def test_klant_hervat_eigen_vaste_bestelling(self) -> None:
        self.assertEqual(self._post(self.klant, self.schedule), 200)
        self.schedule.refresh_from_db()
        self.assertIsNone(self.schedule.paused_until)

    def test_hervat_op_niet_gepauzeerd_is_400(self) -> None:
        self._pauzeer(tot=date(2026, 5, 5), volgende=date(2026, 5, 15))
        self.assertEqual(self._post(self.klant, self.schedule), 400)

    def test_andermans_vaste_bestelling_onbereikbaar(self) -> None:
        from customers.models import Customer

        ander = Customer.objects.create(tenant=self.tenant, name="Ander", email="ander@x.nl")
        andere = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=ander,
            template_order=self.schedule.template_order,
            frequency="weekly",
            start_date=date(2026, 5, 15),
            next_run_date=date(2026, 6, 5),
            paused_until=date(2026, 5, 29),
            created_by_tenant=True,
        )
        self.assertIn(self._post(self.klant, andere), (403, 404))
        andere.refresh_from_db()
        self.assertEqual(andere.paused_until, date(2026, 5, 29))

    def test_andere_tenant_onbereikbaar(self) -> None:
        andere = OrderSchedule.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            template_order=None,
            frequency="weekly",
            start_date=date(2026, 5, 15),
            next_run_date=date(2026, 6, 5),
            paused_until=date(2026, 5, 29),
            created_by_tenant=True,
        )
        self.assertIn(self._post(self.klant, andere), (403, 404))
        andere.refresh_from_db()
        self.assertEqual(andere.paused_until, date(2026, 5, 29))


class KlantgrensTests(_PauzeBase):
    """Koude blik 4 okt (C): klant met langere besteltijd krijgt geen te vroege dag."""

    def setUp(self) -> None:
        super().setUp()
        # Klant 3 dagen: vr 8 mei kon tot di 5 mei 18:00 (voorbij); bakkerij 2 dagen nog niet.
        self.price_category.order_cutoff_days = 3
        self.price_category.save(update_fields=["order_cutoff_days"])
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        self.schedule.refresh_from_db()

    def test_hervat_slaat_een_dag_binnen_de_klantgrens_over(self) -> None:
        self.assertEqual(eerste_dag_na_hervatten(self.schedule), date(2026, 5, 15))

    def test_zelf_gekozen_eerste_dag_binnen_de_klantgrens_weigert(self) -> None:
        from recurring_orders.services.ritme_start import eerste_dag_nieuw_ritme
        from recurring_orders.services.template_edit import DateNotBookableError

        OrderSchedule.objects.filter(pk=self.schedule.pk).update(paused_until=None)
        self.schedule.refresh_from_db()
        with self.assertRaises(DateNotBookableError) as ctx:
            eerste_dag_nieuw_ritme(self.schedule, "weekly", [], None, gekozen=date(2026, 5, 8))
        self.assertIn("besteltijd al voorbij", str(ctx.exception))


class OverslaanOverleeftHervattenTests(_PauzeBase):
    """Tripwire F (koude blik, 4 okt): Sla over, dan Hervat, mag de dag niet terugbrengen."""

    def test_overgeslagen_dag_komt_na_hervatten_niet_terug(self) -> None:
        from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException
        from recurring_orders.services.create import skip_next_run
        from recurring_orders.services.overgeslagen import overgeslagen_dagen

        skip_next_run(self.schedule, actor_user=self.user)  # slaat vr 5 juni over
        self.schedule.refresh_from_db()
        self.assertTrue(
            ScheduleRunException.objects.filter(
                schedule=self.schedule, run_date=date(2026, 6, 5), soort=SOORT_OVERSLAAN
            ).exists()
        )
        resume_schedule(self.schedule, actor_user=self.user)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 8))
        self.assertIn(date(2026, 6, 5), overgeslagen_dagen(self.schedule))

    def test_hervatten_kiest_geen_overgeslagen_eerste_dag(self) -> None:
        from core.models.audit_log import ActorType
        from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException

        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=date(2026, 5, 8),
            soort=SOORT_OVERSLAAN,
            regels=[],
            created_by_actor=ActorType.CUSTOMER,
        )
        self.assertEqual(eerste_dag_na_hervatten(self.schedule), date(2026, 5, 15))


class OverslaanViaEchtePauzeTests(_ExtraInOrderBase):
    """Koude blik Fase B, bevinding 1 en 2: via de echte services, niet via `.update()`.

    Basis: wekelijks vrijdag vanaf 15 mei, klaarstaand vr 8 mei, klok wo 6 mei.
    """

    def setUp(self) -> None:
        super().setUp()
        self.klaar.delete()

    def _uitzondering(self, dag: date) -> Any:
        from recurring_orders.models import ScheduleRunException

        return ScheduleRunException.objects.filter(schedule=self.schedule, run_date=dag).first()

    def test_overslaan_dan_pauze_dan_hervat_houdt_de_dag_overgeslagen(self) -> None:
        from recurring_orders.services import pause_schedule
        from recurring_orders.services.create import skip_next_run
        from recurring_orders.services.overgeslagen import overgeslagen_dagen

        skip_next_run(self.schedule, actor_user=self.user)  # vr 15 mei
        self.schedule.refresh_from_db()
        pause_schedule(self.schedule, until_date=date(2026, 5, 22), actor_user=self.user)
        self.schedule.refresh_from_db()
        self.assertIsNotNone(self._uitzondering(date(2026, 5, 15)))
        resume_schedule(self.schedule, actor_user=self.user)
        self.schedule.refresh_from_db()
        self.assertNotEqual(self.schedule.volgende_levering, date(2026, 5, 15))
        self.assertIn(date(2026, 5, 15), overgeslagen_dagen(self.schedule))

    def test_pauzemail_noemt_een_overgeslagen_dag_niet_als_vervallen(self) -> None:
        from unittest.mock import patch

        from recurring_orders.services import pause_schedule
        from recurring_orders.services.create import skip_next_run

        skip_next_run(self.schedule, actor_user=self.user)
        self.schedule.refresh_from_db()
        with patch("recurring_orders.services.create._enqueue_pause_confirmation") as mail:
            pause_schedule(self.schedule, until_date=date(2026, 5, 22), actor_user=self.user)
        self.assertEqual(mail.call_count, 1)
        self.assertFalse(mail.call_args.kwargs.get("vervallen"))

    def test_door_de_generator_gepasseerde_dag_vervalt_nooit_in_een_mail(self) -> None:
        from core.models.audit_log import ActorType
        from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException
        from recurring_orders.services.generate import generate_due_order
        from recurring_orders.services.uitzondering_opruimen import ruim_uitzonderingen_op

        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=date(2026, 5, 15),
            soort=SOORT_OVERSLAAN,
            regels=[],
            created_by_actor=ActorType.CUSTOMER,
        )
        self.assertIsNone(generate_due_order(self.schedule))
        self.schedule.refresh_from_db()
        self.assertIsNotNone(self._uitzondering(date(2026, 5, 15)).afgehandeld_op)
        self.assertEqual(ruim_uitzonderingen_op(self.schedule).dagen, [])
        self.assertIsNotNone(self._uitzondering(date(2026, 5, 15)))
