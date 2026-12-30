"""Alleen deze levering anders (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_16a).

`_ExtraInOrderBase`: wekelijks 2x Brood vanaf vr 15 mei, klaarstaand vr 8 mei (te wijzigen tot
wo 6 mei 18:00; klok wo 6 mei 12:00).
"""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest.mock import patch

from core.models import ActivityLog
from recurring_orders.models import (
    SOORT_AFWIJKEND,
    SOORT_OVERSLAAN,
    OrderSchedule,
    ScheduleRunException,
)
from recurring_orders.services.levering_scope import (
    GeenLeveringError,
    LeveringVastError,
    wijzig_alleen_deze,
)
from recurring_orders.services.template_edit import (
    CapacityExceededError,
    InactiveScheduleError,
    InvalidProductForTemplateError,
)
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

VR_8 = date(2026, 5, 8)
VR_22 = date(2026, 5, 22)


class AlleenDezeTests(_ExtraInOrderBase):
    def _wijzig(self, dag: date, actie: Any, regels: list[dict[str, Any]] | None = None) -> Any:
        with patch("notifications.email_queue.enqueue.enqueue"):
            return wijzig_alleen_deze(
                self.schedule,
                dag,
                actie=actie,
                regels=regels,
                actor_user=self.user,
            )

    def _template(self) -> list[tuple[Any, int]]:
        assert self.schedule.template is not None
        return [(r.product_id, r.quantity) for r in self.schedule.template.lines.all()]

    def _klaar_regels(self) -> list[tuple[Any, int]]:
        return sorted((r.product_id, r.quantity) for r in self.klaar.lines.all())

    # Klaarstaande bestelling
    def test_klaarstaand_regels_wijzigt_order_niet_template(self) -> None:
        uitkomst = self._wijzig(VR_8, "regels", [{"product_id": self.brood.pk, "quantity": 3}])
        self.assertEqual(uitkomst.soort, "klaarstaand")
        self.assertEqual(self._klaar_regels(), [(self.brood.pk, 3)])
        self.assertEqual(self._template(), [(self.brood.pk, 2)])
        self.assertFalse(ScheduleRunException.objects.exists())

    def test_klaarstaand_gewoon_zet_terug_op_vaste_regels(self) -> None:
        self._wijzig(VR_8, "regels", [{"product_id": self.croissant.pk, "quantity": 1}])
        self._wijzig(VR_8, "gewoon")
        self.assertEqual(self._klaar_regels(), [(self.brood.pk, 2)])

    def test_klaarstaand_overslaan_annuleert(self) -> None:
        self._wijzig(VR_8, "overslaan")
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "cancelled")

    def test_klaarstaand_vast_weigert(self) -> None:
        self.klaar.delete()
        self._klaarstaand(date(2026, 5, 7))
        with self.assertRaises(LeveringVastError):
            self._wijzig(date(2026, 5, 7), "regels", [{"product_id": self.brood.pk, "quantity": 3}])

    def test_klaarstaand_betaald_weigert(self) -> None:
        with (
            patch("recurring_orders.services.levering.al_betaald", return_value=True),
            self.assertRaises(LeveringVastError),
        ):
            self._wijzig(VR_8, "overslaan")
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "processing")

    # Geplande levering (nog geen bestelling)
    def test_gepland_regels_maakt_uitzondering(self) -> None:
        uitkomst = self._wijzig(VR_22, "regels", [{"product_id": self.croissant.pk, "quantity": 4}])
        self.assertEqual(uitkomst.soort, "gepland")
        u = ScheduleRunException.objects.get(run_date=VR_22)
        self.assertEqual(u.soort, SOORT_AFWIJKEND)
        self.assertEqual(
            [(r["product_id"], r["quantity"]) for r in u.regels], [(self.croissant.pk, 4)]
        )
        self.assertEqual(self._template(), [(self.brood.pk, 2)])

    def test_gepland_overslaan_en_gewoon(self) -> None:
        self._wijzig(VR_22, "overslaan")
        self.assertEqual(ScheduleRunException.objects.get(run_date=VR_22).soort, SOORT_OVERSLAAN)
        self._wijzig(VR_22, "gewoon")
        self.assertFalse(ScheduleRunException.objects.exists())

    def test_gepland_capaciteit_vol_weigert_netjes(self) -> None:
        self.croissant.daily_capacity = 2
        self.croissant.save(update_fields=["daily_capacity"])
        with self.assertRaises(CapacityExceededError):
            self._wijzig(VR_22, "regels", [{"product_id": self.croissant.pk, "quantity": 5}])
        self.assertFalse(ScheduleRunException.objects.exists())

    def test_logt_scope_en_datum(self) -> None:
        self._wijzig(VR_22, "overslaan")
        log = ActivityLog.objects.get(action="recurring_levering_alleen_deze")
        self.assertEqual(log.changes["run_date"], "2026-05-22")
        self.assertEqual(log.changes["scope"], "alleen_deze")

    # Fail-closed
    def test_datum_zonder_levering_weigert(self) -> None:
        with self.assertRaises(GeenLeveringError):
            self._wijzig(date(2026, 5, 23), "overslaan")

    def test_niet_lopend_weigert(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(is_active=False)
        with self.assertRaises(InactiveScheduleError):
            self._wijzig(VR_22, "overslaan")

    def test_product_van_andere_tenant_weigert(self) -> None:
        vreemd = self._product(self.other_tenant, "Vreemd", self.brood.prices.first().price)  # type: ignore[union-attr]
        with self.assertRaises(InvalidProductForTemplateError):
            self._wijzig(VR_22, "regels", [{"product_id": vreemd.pk, "quantity": 1}])

    def test_lege_regels_weigert(self) -> None:
        with self.assertRaises(GeenLeveringError):
            self._wijzig(VR_22, "regels", [])


class DezeEnVolgendeTests(_ExtraInOrderBase):
    """COMMIT_16b: vanaf die datum geldt de nieuwe bestelling; eerdere blijven."""

    def _volgende(self, dag: date, regels: list[dict[str, Any]], **kw: Any) -> Any:
        from recurring_orders.services.levering_scope import wijzig_deze_en_volgende

        with (
            patch("notifications.email_queue.enqueue.enqueue") as mail,
            self.captureOnCommitCallbacks(execute=True),
        ):
            uitkomst = wijzig_deze_en_volgende(
                self.schedule, dag, regels=regels, actor_user=self.user, **kw
            )
        self.mail = mail
        return uitkomst

    def _set(self, weekday: int | None) -> list[tuple[Any, int]]:
        assert self.schedule.template is not None
        qs = (
            self.schedule.template.lines.filter(weekday=weekday)
            if weekday is not None
            else (self.schedule.template.lines.filter(weekday__isnull=True))
        )
        return [(r.product_id, r.quantity) for r in qs.order_by("id")]

    def test_later_datum_eerdere_geplande_houdt_oude_regels(self) -> None:
        uitkomst = self._volgende(VR_22, [{"product_id": self.brood.pk, "quantity": 5}])
        self.assertEqual(self._set(None), [(self.brood.pk, 5)])
        self.assertEqual(uitkomst.behouden, [date(2026, 5, 15)])
        u = ScheduleRunException.objects.get(run_date=date(2026, 5, 15))
        self.assertEqual([(r["product_id"], r["quantity"]) for r in u.regels], [(self.brood.pk, 2)])
        self.klaar.refresh_from_db()
        self.assertEqual(
            [(r.product_id, r.quantity) for r in self.klaar.lines.all()], [(self.brood.pk, 2)]
        )
        self.assertEqual(self.mail.call_args.kwargs["mail_type"], "recurring_schedule_changed")

    def test_op_klaarstaande_datum_gaat_de_bestelling_mee(self) -> None:
        uitkomst = self._volgende(VR_8, [{"product_id": self.brood.pk, "quantity": 4}])
        self.assertEqual(uitkomst.behouden, [])
        self.assertEqual([o.pk for o in uitkomst.meegegaan], [self.klaar.pk])
        self.klaar.refresh_from_db()
        self.assertEqual(
            [(r.product_id, r.quantity) for r in self.klaar.lines.all()], [(self.brood.pk, 4)]
        )

    def test_online_te_betalen_klaarstaande_blijft_staan(self) -> None:
        self.klaar.payment_method = "mollie"
        self.klaar.save(update_fields=["payment_method"])
        uitkomst = self._volgende(VR_8, [{"product_id": self.brood.pk, "quantity": 4}])
        self.assertEqual([o.pk for o in uitkomst.blijft_staan], [self.klaar.pk])
        self.assertEqual(self._set(None), [(self.brood.pk, 4)])

    def test_meerdere_dagen_alleen_die_weekdag(self) -> None:
        self.klaar.delete()
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency="specific_weekdays", weekday_mask=[1, 4], next_run_date=date(2026, 5, 12)
        )
        self.schedule.refresh_from_db()
        uitkomst = self._volgende(VR_22, [{"product_id": self.croissant.pk, "quantity": 6}])
        self.assertEqual(uitkomst.weekday, 4)
        self.assertEqual(self._set(4), [(self.croissant.pk, 6)])
        self.assertEqual(self._set(None), [(self.brood.pk, 2)])
        self.assertEqual(uitkomst.behouden, [date(2026, 5, 15)])

    def test_tweede_keer_dezelfde_weekdag_wijzigt_de_set(self) -> None:
        self.klaar.delete()
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency="specific_weekdays", weekday_mask=[1, 4], next_run_date=date(2026, 5, 12)
        )
        self.schedule.refresh_from_db()
        self._volgende(VR_22, [{"product_id": self.croissant.pk, "quantity": 6}])
        self._volgende(date(2026, 5, 29), [{"product_id": self.croissant.pk, "quantity": 3}])
        self.assertEqual(self._set(4), [(self.croissant.pk, 3)])

    def test_datum_zonder_levering_weigert(self) -> None:
        with self.assertRaises(GeenLeveringError):
            self._volgende(date(2026, 5, 23), [{"product_id": self.brood.pk, "quantity": 1}])
        self.assertEqual(self._set(None), [(self.brood.pk, 2)])
