"""Deze en alle volgende: vondsten uit de koude blik Fase B (bevinding 4, 5 en 7).

`_ExtraInOrderBase`: wekelijks 2x Brood vanaf vr 15 mei, klaarstaand vr 8 mei (te wijzigen tot
wo 6 mei 18:00; klok wo 6 mei 12:00).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from core.models.audit_log import ActorType
from recurring_orders.models import (
    SOORT_AFWIJKEND,
    SOORT_OVERSLAAN,
    OrderSchedule,
    ScheduleRunException,
    ScheduleTemplateLine,
)
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

VR_8, VR_15, VR_22 = date(2026, 5, 8), date(2026, 5, 15), date(2026, 5, 22)


class _Basis(_ExtraInOrderBase):
    def _volgende(self, dag: date, regels: list[dict[str, Any]]) -> Any:
        from recurring_orders.services.levering_scope import wijzig_deze_en_volgende

        with (
            patch("notifications.email_queue.enqueue.enqueue") as mail,
            self.captureOnCommitCallbacks(execute=True),
        ):
            uitkomst = wijzig_deze_en_volgende(
                self.schedule, dag, regels=regels, actor_user=self.user
            )
        self.mail = mail
        return uitkomst

    def _uitzondering(self, dag: date, soort: str) -> None:
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=dag,
            soort=soort,
            regels=(
                [{"product_id": self.croissant.pk, "quantity": 9}]
                if soort == SOORT_AFWIJKEND
                else []
            ),
            created_by_actor=ActorType.CUSTOMER,
        )


class DagZelfTests(_Basis):
    """Bevinding 4: op de gekozen dag zelf geldt de nieuwe vaste bestelling."""

    def test_eenmalig_anders_op_de_dag_vervalt(self) -> None:
        from recurring_orders.services.regels_voor import regels_voor

        self._uitzondering(VR_22, SOORT_AFWIJKEND)
        self._volgende(VR_22, [{"product_id": self.brood.pk, "quantity": 5}])
        uitkomst = regels_voor(self.schedule, VR_22)
        self.assertEqual(uitkomst.bron, "gedeeld")
        self.assertEqual(
            [(r.product_id, r.quantity) for r in uitkomst.regels], [(self.brood.pk, 5)]
        )

    def test_overgeslagen_op_de_dag_vervalt(self) -> None:
        self._uitzondering(VR_22, SOORT_OVERSLAAN)
        self._volgende(VR_22, [{"product_id": self.brood.pk, "quantity": 5}])
        self.assertFalse(ScheduleRunException.objects.filter(run_date=VR_22).exists())


class MailTests(_Basis):
    """Bevinding 5: de mail zegt vanaf wanneer en wat er met de klaarstaande gebeurde."""

    def _context(self) -> dict[str, Any]:
        from notifications.context.recurring_schedule_changed import (
            build_recurring_schedule_changed_context,
        )

        return build_recurring_schedule_changed_context(
            self.schedule, self.mail.call_args.kwargs["context_ids"]
        )

    def test_meegegane_klaarstaande_heet_aangepast(self) -> None:
        self._volgende(VR_8, [{"product_id": self.brood.pk, "quantity": 4}])
        context = self._context()
        self.assertEqual(context["klaar_soort"], "")
        self.assertIn("Dit geldt vanaf vrijdag 08 mei.", context["vanaf_zinnen"])
        self.assertTrue(any("is ook al aangepast" in z for z in context["vanaf_zinnen"]))
        self.assertFalse(any("keer erna" in z for z in context["vanaf_zinnen"]))

    def test_tussenliggende_leveringen_blijven_en_dat_staat_erin(self) -> None:
        self._volgende(VR_22, [{"product_id": self.brood.pk, "quantity": 4}])
        zinnen = self._context()["vanaf_zinnen"]
        self.assertIn("Dit geldt vanaf vrijdag 22 mei.", zinnen)
        self.assertIn("Je levering op vr 15 mei blijft zoals hij was.", zinnen)

    def test_een_weekdag_zegt_dat_en_toont_die_dag(self) -> None:
        self.klaar.delete()
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency="specific_weekdays", weekday_mask=[1, 4], next_run_date=date(2026, 5, 12)
        )
        self.schedule.refresh_from_db()
        self._volgende(VR_22, [{"product_id": self.croissant.pk, "quantity": 6}])
        context = self._context()
        self.assertTrue(
            context["vanaf_zinnen"][0].endswith("Je andere dagen blijven zoals ze zijn.")
        )
        self.assertEqual(context["kaart_intro"], "Zo zien je vrijdagen er vanaf dan uit:")
        self.assertEqual([r["quantity"] for r in context["kaart_regels"]], [6])


class BehoudTests(_Basis):
    """Bevinding 7: vastgezette dagen zijn geen eenmalige keuze en wijken voor het geheel."""

    def test_vastgezette_dag_is_behoud_en_gepland_in_de_agenda(self) -> None:
        from shop.services.agenda import komende_leveringen

        self._volgende(VR_22, [{"product_id": self.brood.pk, "quantity": 5}])
        u = ScheduleRunException.objects.get(run_date=VR_15)
        self.assertTrue(u.behoud)
        rij = next(r for r in komende_leveringen(self.customer, self.tenant) if r.datum == VR_15)
        self.assertEqual(rij.soort, "gepland")
        self.assertEqual([r.aantal for r in rij.regels], [2])

    def test_wijziging_van_het_geheel_haalt_behoud_en_dagsets_weg_zonder_vervalt_melding(
        self,
    ) -> None:
        from recurring_orders.services.vaste_bestelling_wijzig import wijzig_vaste_bestelling

        self._volgende(VR_22, [{"product_id": self.brood.pk, "quantity": 5}])
        assert self.schedule.template is not None
        ScheduleTemplateLine.objects.create(
            template=self.schedule.template, product=self.croissant, quantity=1, weekday=4
        )
        with patch("notifications.email_queue.enqueue.enqueue"):
            uitkomst = wijzig_vaste_bestelling(
                self.schedule,
                regels=[{"product_id": self.brood.pk, "quantity": 7}],
                actor_user=self.user,
                actor_type=ActorType.CUSTOMER,
            )
        self.assertFalse(ScheduleRunException.objects.filter(behoud=True).exists())
        self.assertFalse(self.schedule.template.lines.filter(weekday__isnull=False).exists())
        self.assertNotIn("uitzondering_vervallen", uitkomst.onderdelen)

    def test_eenmalige_keuze_blijft_bij_wijziging_van_het_geheel(self) -> None:
        from recurring_orders.services.vaste_bestelling_wijzig import wijzig_vaste_bestelling

        self._uitzondering(VR_22, SOORT_OVERSLAAN)
        with patch("notifications.email_queue.enqueue.enqueue"):
            wijzig_vaste_bestelling(
                self.schedule,
                regels=[{"product_id": self.brood.pk, "quantity": 7}],
                actor_user=self.user,
                actor_type=ActorType.CUSTOMER,
            )
        self.assertTrue(ScheduleRunException.objects.filter(run_date=VR_22).exists())


class _DagsetsBasis(_Basis):
    """Ritme di + vr; klaarstaand vr 8 mei (2x Brood). Vrijdag-set: 3x Croissant."""

    def setUp(self) -> None:
        super().setUp()
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency="specific_weekdays", weekday_mask=[1, 4], next_run_date=date(2026, 5, 12)
        )
        self.schedule.refresh_from_db()
        assert self.schedule.template is not None
        self.template = self.schedule.template
        self.vrijdag = ScheduleTemplateLine.objects.create(
            template=self.template, product=self.croissant, quantity=3, weekday=4
        )

    def _wijzig(self, regels: list[dict[str, Any]], **kw: Any) -> Any:
        from recurring_orders.services.vaste_bestelling_wijzig import wijzig_vaste_bestelling

        with patch("notifications.email_queue.enqueue.enqueue"):
            return wijzig_vaste_bestelling(
                self.schedule, regels=regels, actor_user=self.user, actor_type=ActorType.STAFF, **kw
            )


class DagsetsGeheelTests(_DagsetsBasis):
    """Ronde 2, bevinding 2 en 3: het geheel wijzigen met sets per weekdag."""

    def test_weekdagen_met_set(self) -> None:
        from recurring_orders.services.regels_voor import dagsets_hint, weekdagen_met_set

        self.assertEqual(weekdagen_met_set(self.template.lines.all()), [4])
        self.vrijdag.delete()
        self.assertEqual(weekdagen_met_set(self.template.lines.all()), [])
        self.assertEqual(dagsets_hint(self.schedule, self.template.lines.all()), "")

    def test_backoffice_ziet_de_waarschuwing(self) -> None:
        from recurring_orders.services.wijzig_formulier import wijzig_formulier

        hint = wijzig_formulier(self.schedule)["dagsets_hint"]
        self.assertIn("Op vrijdag staat een aparte bestelling", hint)

    def test_wijziging_noemt_de_vervallen_set_in_de_mail(self) -> None:
        from notifications.context.recurring_schedule_changed import _rijen

        uitkomst = self._wijzig([{"product_id": self.brood.pk, "quantity": 5}])
        self.assertIn("dagsets_vervallen", uitkomst.onderdelen)
        v = next(x for x in uitkomst.veranderingen if x.onderdeel == "dagsets_vervallen")
        rijen = _rijen(self.schedule, [{"onderdeel": v.onderdeel, "oud": v.oud, "nieuw": None}])
        self.assertEqual(rijen[0]["oud"], "op vrijdag")
        self.assertFalse(self.template.lines.filter(weekday__isnull=False).exists())

    def test_klaarstaande_op_een_setdag_krijgt_precies_de_nieuwe_stand(self) -> None:
        # De klaarstaande van vr 8 mei volgt de vrijdag-set (3x Croissant).
        self.klaar.lines.all().delete()
        self._regel(self.klaar, self.croissant, 3, Decimal("2.00"))
        self._wijzig([{"product_id": self.brood.pk, "quantity": 5}])
        self.klaar.refresh_from_db()
        stand = sorted((r.product_id, r.quantity) for r in self.klaar.lines.all())
        self.assertEqual(stand, [(self.brood.pk, 5)])

    def test_elke_dag_een_set_dan_wijzigt_het_geheel_vanaf_de_volgende_set(self) -> None:
        from recurring_orders.services.regels_voor import geheel_bron

        dinsdag = ScheduleTemplateLine.objects.create(
            template=self.template, product=self.brood, quantity=1, weekday=1
        )
        bron = geheel_bron(self.schedule, self.template.lines.all())
        self.assertEqual([r.pk for r in bron], [dinsdag.pk])  # volgende levering di 12 mei
        uitkomst = self._wijzig(
            [{"line_id": dinsdag.pk, "product_id": self.brood.pk, "quantity": 4}], regels_op_id=True
        )
        self.assertIn("regels", uitkomst.onderdelen)
        gedeeld = [(r.product_id, r.quantity) for r in self.template.lines.filter(weekday=None)]
        self.assertEqual(gedeeld, [(self.brood.pk, 4)])
        self.assertFalse(self.template.lines.filter(weekday__isnull=False).exists())


class Ronde3Tests(_DagsetsBasis):
    """Koude blik ronde 3: datum mee in dezelfde opslag, overslaan niet melden, eerlijke hint."""

    def _dinsdag(self) -> ScheduleTemplateLine:
        return ScheduleTemplateLine.objects.create(
            template=self.template, product=self.brood, quantity=1, weekday=1
        )

    def test_producten_en_volgende_keer_in_een_opslag(self) -> None:
        dinsdag = self._dinsdag()
        uitkomst = self._wijzig(
            [{"line_id": dinsdag.pk, "product_id": self.brood.pk, "quantity": 4}],
            regels_op_id=True,
            datum=VR_15,
        )
        self.assertIn("regels", uitkomst.onderdelen)
        gedeeld = [(r.product_id, r.quantity) for r in self.template.lines.filter(weekday=None)]
        self.assertEqual(gedeeld, [(self.brood.pk, 4)])

    def test_hint_noemt_alleen_de_set_die_vervalt(self) -> None:
        from recurring_orders.services.regels_voor import dagsets_hint

        self._dinsdag()  # elke dag een set; de volgende levering is di 12 mei
        hint = dagsets_hint(self.schedule, self.template.lines.all())
        self.assertIn("Op vrijdag staat een aparte bestelling", hint)
        self.assertNotIn("dinsdag", hint)

    def test_overgeslagen_dag_die_wegvalt_staat_niet_in_de_mail(self) -> None:
        from recurring_orders.services.vaste_bestelling_wijzig import Ritme

        self.vrijdag.delete()
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=date(2026, 5, 19),  # dinsdag; valt weg als het ritme alleen vrijdag wordt
            soort=SOORT_OVERSLAAN,
            regels=[],
            created_by_actor=ActorType.CUSTOMER,
        )
        uitkomst = self._wijzig_ritme(
            Ritme(frequency="specific_weekdays", weekday_mask=[4], interval_days=None)
        )
        self.assertIn("ritme", uitkomst.onderdelen)
        self.assertNotIn("uitzondering_vervallen", uitkomst.onderdelen)

    def _wijzig_ritme(self, ritme: Any) -> Any:
        from recurring_orders.services.vaste_bestelling_wijzig import wijzig_vaste_bestelling

        with patch("notifications.email_queue.enqueue.enqueue"):
            return wijzig_vaste_bestelling(
                self.schedule, ritme=ritme, actor_user=self.user, actor_type=ActorType.STAFF
            )


class VasteDeelSnapshotTests(_Basis):
    """Ronde 3, bevinding 3: één pure rekensom voor het vaste deel (API en lade)."""

    def test_extra_alleen_van_de_kale_regel_af(self) -> None:
        from types import SimpleNamespace

        from recurring_orders.services.levering_scope import vaste_deel_snapshot

        def regel(qty: int, opties: list[Any], tekst: str = "") -> Any:
            return SimpleNamespace(
                product_id=self.croissant.pk,
                product=self.croissant,
                quantity=qty,
                selected_options=opties,
                custom_text=tekst,
            )

        regels = [regel(2, []), regel(1, []), regel(1, [{"id": 9}]), regel(1, [], "Fijne dag")]
        stand = {
            (tuple(r["option_ids"]), r["custom_text"]): r["quantity"]
            for r in vaste_deel_snapshot(regels, {self.croissant.pk: 2})
        }
        self.assertEqual(stand, {((), ""): 1, ((9,), ""): 1, ((), "Fijne dag"): 1})

    def test_nooit_onder_nul_en_zonder_extra_gelijk(self) -> None:
        from types import SimpleNamespace

        from recurring_orders.services.levering_scope import vaste_deel_snapshot

        r = SimpleNamespace(
            product_id=self.brood.pk,
            product=self.brood,
            quantity=1,
            selected_options=[],
            custom_text=None,
        )
        self.assertEqual(vaste_deel_snapshot([r], {self.brood.pk: 5})[0]["quantity"], 0)
        self.assertEqual(vaste_deel_snapshot([r], {})[0]["quantity"], 1)


class LogEnMailWijzigingTests(_Basis):
    def test_zonder_verschil_geen_log_en_geen_mail(self) -> None:
        from core.models import ActivityLog
        from recurring_orders.services.levering_scope import log_en_mail_wijziging

        regels = [{"product_id": self.brood.pk, "quantity": 2, "option_ids": [], "custom_text": ""}]
        voor = ActivityLog.objects.count()
        with patch("recurring_orders.services.vaste_bestelling_mail.plan_wijzig_mail") as mail:
            log_en_mail_wijziging(
                self.schedule, regels, regels, self.user, ActorType.CUSTOMER, mail=True
            )
        self.assertEqual(ActivityLog.objects.count(), voor)
        mail.assert_not_called()
