"""Uitzondering vervalt netjes bij verschuiven (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_15).

FIXED_NOW woensdag 6 mei 2026. Vaste bestelling uit `_ExtraInOrderBase`: wekelijks vanaf
vrijdag 15 mei (2x Brood); de klaarstaande van 8 mei weggehaald.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

from core.models.audit_log import ActorType
from recurring_orders.models import (
    SOORT_AFWIJKEND,
    SOORT_OVERSLAAN,
    OrderSchedule,
    ScheduleRunException,
    ScheduleTemplateLine,
)
from recurring_orders.services.uitzondering_opruimen import ruim_uitzonderingen_op
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

VR_22 = date(2026, 5, 22)
VR_29 = date(2026, 5, 29)


class OpruimenTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.klaar.delete()

    def _uitzondering(self, dag: date) -> ScheduleRunException:
        return ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=dag,
            soort=SOORT_OVERSLAAN,
            created_by_actor=ActorType.CUSTOMER,
        )

    def _dagen(self) -> list[date]:
        return list(
            ScheduleRunException.objects.filter(schedule=self.schedule)
            .order_by("run_date")
            .values_list("run_date", flat=True)
        )

    def test_dag_verzetten_laat_uitzondering_buiten_de_reeks_vervallen(self) -> None:
        from recurring_orders.services.vaste_bestelling_wijzig import wijzig_vaste_bestelling

        # Eenmalig anders op vr 22 mei wordt gemeld; een overgeslagen vr 29 mei gaat stil weg
        # (koude blik ronde 3, bevinding 2).
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=VR_22,
            soort=SOORT_AFWIJKEND,
            regels=[{"product_id": self.croissant.pk, "quantity": 2}],
            created_by_actor=ActorType.CUSTOMER,
        )
        self._uitzondering(VR_29)
        with (
            patch("notifications.email_queue.enqueue.enqueue"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            uitkomst = wijzig_vaste_bestelling(
                self.schedule, datum=date(2026, 5, 14), actor_user=self.user
            )
        self.assertEqual(self._dagen(), [])
        vervallen = [v for v in uitkomst.veranderingen if v.onderdeel == "uitzondering_vervallen"]
        self.assertEqual(vervallen[0].oud, ["2026-05-22"])

    def test_uitzondering_die_op_de_reeks_blijft_staat_er_nog(self) -> None:
        self._uitzondering(VR_22)
        self._uitzondering(date(2026, 5, 23))  # zaterdag: geen levering, overgeslagen
        ScheduleRunException.objects.create(  # zondag: geen levering, eenmalig anders
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=date(2026, 5, 24),
            soort=SOORT_AFWIJKEND,
            regels=[{"product_id": self.croissant.pk, "quantity": 2}],
            created_by_actor=ActorType.CUSTOMER,
        )
        uit = ruim_uitzonderingen_op(self.schedule)
        self.assertEqual(self._dagen(), [VR_22])
        # Gemeld wordt alleen de eigen eenmalige keuze; de overgeslagen zaterdag gaat stil
        # weg (koude blik ronde 2, bevinding 4).
        self.assertEqual(uit.dagen, [date(2026, 5, 24)])

    def test_vastgezette_dag_gaat_stil_weg(self) -> None:
        """Ronde 2, bevinding 5: `behoud` koos de klant niet, dus geen "vervalt"-melding."""
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=date(2026, 5, 23),  # zaterdag: geen levering
            soort=SOORT_AFWIJKEND,
            regels=[{"product_id": self.croissant.pk, "quantity": 2}],
            created_by_actor=ActorType.CUSTOMER,
            behoud=True,
        )
        uit = ruim_uitzonderingen_op(self.schedule)
        self.assertEqual(uit.dagen, [])
        self.assertEqual(self._dagen(), [])

    def test_pauze_over_een_uitzondering_laat_hem_vervallen_en_noemt_hem(self) -> None:
        from recurring_orders.services.create import pause_schedule

        # Eenmalig anders in de pauze vervalt en staat in de mail; overslaan in de pauze
        # blijft stil staan, zodat eerder hervatten hem niet terugbrengt (koude blik Fase B).
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=VR_22,
            soort=SOORT_AFWIJKEND,
            regels=[{"product_id": self.croissant.pk, "quantity": 2}],
            created_by_actor=ActorType.CUSTOMER,
        )
        self._uitzondering(VR_29)
        self._uitzondering(date(2026, 6, 5))
        with (
            patch("recurring_orders.services.create.enqueue") as mail,
            self.captureOnCommitCallbacks(execute=True),
        ):
            pause_schedule(self.schedule, until_date=VR_29, actor_user=self.user)
        self.assertEqual(self._dagen(), [VR_29, date(2026, 6, 5)])
        self.assertEqual(mail.call_args.kwargs["context_ids"]["vervallen"], ["2026-05-22"])

    def test_ritme_naar_minder_weekdagen_laat_de_weekdag_set_vervallen(self) -> None:
        from recurring_orders.services.template_edit import update_frequency

        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency="specific_weekdays", weekday_mask=[1, 4]
        )
        self.schedule.refresh_from_db()
        assert self.schedule.template is not None
        dinsdag = ScheduleTemplateLine.objects.create(
            template=self.schedule.template, product=self.croissant, quantity=3, weekday=1
        )
        vrijdag = ScheduleTemplateLine.objects.create(
            template=self.schedule.template, product=self.croissant, quantity=4, weekday=4
        )
        update_frequency(self.schedule, "specific_weekdays", [4], None, actor_user=self.user)
        self.assertFalse(ScheduleTemplateLine.objects.filter(pk=dinsdag.pk).exists())
        self.assertTrue(ScheduleTemplateLine.objects.filter(pk=vrijdag.pk).exists())

    def test_toegepaste_uitzondering_blijft_als_historie(self) -> None:
        oud = self._klaarstaand(date(2026, 5, 8))
        u = self._uitzondering(date(2026, 5, 8))
        u.toegepast_op_order = oud
        u.save(update_fields=["toegepast_op_order"])
        ruim_uitzonderingen_op(self.schedule)
        self.assertEqual(self._dagen(), [date(2026, 5, 8)])

    def test_andere_tenant_wordt_niet_geraakt(self) -> None:
        ScheduleRunException.objects.bulk_create(
            [
                ScheduleRunException(
                    tenant=self.other_tenant,
                    schedule=self.schedule,
                    run_date=date(2026, 5, 23),
                    soort=SOORT_OVERSLAAN,
                    created_by_actor=ActorType.CUSTOMER,
                )
            ]
        )
        ruim_uitzonderingen_op(self.schedule)
        self.assertEqual(self._dagen(), [date(2026, 5, 23)])


class VervallenZinTests(_ExtraInOrderBase):
    def test_zinnen(self) -> None:
        from notifications.context.uitzondering_vervallen import vervallen_zin

        self.assertEqual(vervallen_zin([]), "")
        self.assertEqual(
            vervallen_zin(["2026-05-22"]),
            "Je eenmalige aanpassing voor vr 22 mei vervalt, want die dag is geen levering meer.",
        )
        self.assertEqual(
            vervallen_zin(["2026-05-29", "2026-05-22", "x"]),
            "Je eenmalige aanpassingen voor vr 22 mei en vr 29 mei vervallen, want die dagen zijn geen levering meer.",
        )
