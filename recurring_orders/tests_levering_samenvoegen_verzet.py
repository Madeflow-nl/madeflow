"""Levering bij een losse bestelling voegen, via `wijzig_alleen_deze` (LEVERING_ANDERE_DAG COMMIT_8).

Basis `_DatumBase`: wekelijks 2x Brood vanaf vr 15 mei, klaarstaand vr 8 mei, klok wo 6 mei
12:00. De losse bestelling heeft 1 Croissant, op rekening, op het afhaalpunt van de vaste.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from core.models import ActivityLog
from notifications.email_queue._renderers_samengevoegd import MAIL_TYPE
from orders.models import Order
from recurring_orders.models import (
    SOORT_AFWIJKEND,
    SOORT_OVERSLAAN,
    OrderSchedule,
    ScheduleExtraLine,
    ScheduleRunException,
)
from recurring_orders.services import generate_due_order
from recurring_orders.services.levering_samenvoegen import SamenvoegVraag
from recurring_orders.services.levering_scope import wijzig_alleen_deze
from recurring_orders.tests_services_levering_datum import (
    DI_12,
    DO_14,
    DO_21,
    VR_8,
    VR_15,
    VR_22,
    VR_29,
    _DatumBase,
)


class _SamenBase(_DatumBase):
    def setUp(self) -> None:
        super().setUp()
        self.losse = self._order(DO_21)
        self._regel(self.losse, self.croissant, 1, Decimal("2.00"))
        self.losse.recalculate_totals()
        self.losse_totaal = self.losse.total

    def _samen(self, van: date, naar: date, samenvoegen: bool | None) -> Any:
        if not getattr(self, "_queue_vast", False):
            # De samenvoegmail gaat na commit de echte queue in; hier nooit naar de broker.
            self._queue_vast = True
            queue = patch("notifications.email_queue.enqueue.enqueue")
            queue.start()
            self.addCleanup(queue.stop)
        with (
            patch("recurring_orders.services.generate.enqueue") as self.mail,
            patch("notifications.services.send_pickup_date_changed"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            return wijzig_alleen_deze(
                self.schedule,
                van,
                actie="datum",
                nieuwe_datum=naar,
                samenvoegen=samenvoegen,
                actor_user=self.user,
            )

    def _regels(self, order: Order) -> list[tuple[str, int]]:
        return sorted((str(r.product), r.quantity) for r in order.lines.select_related("product"))


class SamenvoegVraagTests(_SamenBase):
    def test_zonder_keuze_komt_de_vraag_en_verandert_er_niets(self) -> None:
        voor = list(Order.objects.order_by("pk").values_list("pk", "status", "total"))
        with self.assertRaises(SamenvoegVraag) as vraag:
            self._samen(VR_22, DO_21, None)
        self.assertEqual((vraag.exception.order, vraag.exception.kan_erbij), (self.losse, True))
        self.assertIn("al een bestelling", str(vraag.exception))
        self.assertEqual(
            list(Order.objects.order_by("pk").values_list("pk", "status", "total")), voor
        )
        self.assertFalse(ScheduleRunException.objects.exists())

    def test_apart_maakt_een_eigen_bestelling_zoals_voorheen(self) -> None:
        uitkomst = self._samen(VR_22, DO_21, False)
        self.assertNotEqual(uitkomst.order, self.losse)
        self.assertFalse(uitkomst.samengevoegd)
        self.assertEqual(Order.objects.filter(pickup_date=DO_21).count(), 2)

    def test_gefactureerd_of_online_kan_alleen_apart(self) -> None:
        for velden in ({"payment_method": "mollie"}, {"payment_method": "contant"}):
            with self.subTest(**velden):
                Order.objects.filter(pk=self.losse.pk).update(**velden)
                with self.assertRaises(SamenvoegVraag) as vraag:
                    self._samen(VR_22, DO_21, True)
                self.assertFalse(vraag.exception.kan_erbij)
        self.assertEqual(self._regels(self.losse), [("Croissant", 1)])


class GeplandSamenvoegenTests(_SamenBase):
    def test_regels_gaan_bij_de_losse_en_de_ritmedag_is_overgeslagen(self) -> None:
        uitkomst = self._samen(VR_22, DO_21, True)
        self.assertEqual((uitkomst.order, uitkomst.samengevoegd), (self.losse, True))
        self.assertEqual(self._regels(self.losse), [("Brood", 2), ("Croissant", 1)])
        self.losse.refresh_from_db()
        self.assertGreater(self.losse.total, self.losse_totaal)
        self.assertEqual(Order.objects.filter(pickup_date=DO_21).count(), 1)
        uitz = ScheduleRunException.objects.get(run_date=VR_22)
        self.assertEqual((uitz.soort, uitz.samengevoegd_met), (SOORT_OVERSLAAN, self.losse))
        self.assertEqual(self.mail.call_count, 0)
        log = ActivityLog.objects.get(action="recurring_levering_alleen_deze")
        self.assertTrue(log.changes["samengevoegd"])

    def test_tweede_klik_voegt_niets_dubbel_toe(self) -> None:
        self._samen(VR_22, DO_21, True)
        self.assertEqual(self._samen(VR_22, DO_21, True).order, self.losse)
        self.assertEqual(self._regels(self.losse), [("Brood", 2), ("Croissant", 1)])

    def test_cron_maakt_op_de_ritmedag_niets(self) -> None:
        self._samen(VR_22, DO_21, True)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=VR_22)
        self.schedule.refresh_from_db()
        with patch("recurring_orders.services.generate.enqueue"):
            self.assertIsNone(generate_due_order(self.schedule))
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, VR_29)

    def test_gesloten_ritmedag_kan_erbij(self) -> None:
        self._dicht(VR_22)
        self.assertEqual(self._samen(VR_22, DO_21, True).order, self.losse)

    def test_eenmalig_andere_regels_gaan_mee(self) -> None:
        self._uitzondering(VR_22, SOORT_AFWIJKEND, 5)
        self._samen(VR_22, DO_21, True)
        self.assertEqual(self._regels(self.losse), [("Brood", 5), ("Croissant", 1)])
        self.assertEqual(ScheduleRunException.objects.get().soort, SOORT_OVERSLAAN)

    def test_volgende_keer_met_extra_schuift_door(self) -> None:
        Order.objects.filter(pk=self.losse.pk).update(pickup_date=DO_14)
        extra = ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.croissant,
            quantity=3,
            created_by_actor="customer",
        )
        self._samen(VR_15, DO_14, True)
        self.assertEqual(self._regels(self.losse), [("Brood", 2), ("Croissant", 4)])
        extra.refresh_from_db()
        self.assertEqual(extra.consumed_order, self.losse)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, VR_22)

    def test_past_niet_dan_verandert_er_niets(self) -> None:
        self._capaciteit(1)
        with self.assertRaisesRegex(Exception, "past deze levering er niet meer bij"):
            self._samen(VR_22, DO_21, True)
        self.assertEqual(self._regels(self.losse), [("Croissant", 1)])
        self.assertFalse(ScheduleRunException.objects.exists())


class KlaarstaandSamenvoegenTests(_SamenBase):
    def test_klaarstaande_gaat_erbij_en_vervalt_zonder_mail(self) -> None:
        Order.objects.filter(pk=self.losse.pk).update(pickup_date=DI_12)
        uitkomst = self._samen(VR_8, DI_12, True)
        self.assertEqual((uitkomst.soort, uitkomst.order), ("klaarstaand", self.losse))
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "cancelled")
        self.assertIn(("Croissant", 1), self._regels(self.losse))
        self.assertEqual(
            ScheduleRunException.objects.get(run_date=VR_8).samengevoegd_met, self.losse
        )


class SamenvoegMailTests(_SamenBase):
    """Na samenvoegen één mail (3b, de productowner 4 dec 2026); apart of een tweede klik: geen."""

    def _mails(self, van: date, naar: date, samenvoegen: bool) -> list[Any]:
        self._queue_vast = True  # deze test vangt de queue zelf af
        with patch("notifications.email_queue.enqueue.enqueue") as enqueue:
            self._samen(van, naar, samenvoegen)
        return [c for c in enqueue.call_args_list if c.kwargs["mail_type"] == MAIL_TYPE]

    def test_samenvoegen_plant_een_mail_over_de_losse_bestelling(self) -> None:
        mails = self._mails(VR_22, DO_21, True)
        self.assertEqual(len(mails), 1)
        self.assertEqual(
            mails[0].kwargs["context_ids"],
            {"order_id": self.losse.id, "schedule_id": self.schedule.id, "run_date": "2026-05-22"},
        )
        self.assertEqual(
            mails[0].kwargs["idempotency_key"],
            f"levering-samengevoegd:{self.schedule.id}:2026-05-22",
        )
        self.assertEqual(self._mails(VR_22, DO_21, True), [])

    def test_apart_geen_samenvoegmail(self) -> None:
        self.assertEqual(self._mails(VR_22, DO_21, False), [])


class VerzetteKlaarstaandeSamenvoegenTests(_SamenBase):
    """Koude blik COMMIT_8: een eerder verzette klaarstaande bestelling (ritmedag vr 8, nu za 9)."""

    def test_uitzondering_op_de_ritmedag_en_tweede_klik_dezelfde(self) -> None:
        za_9 = date(2026, 5, 9)
        Order.objects.filter(pk=self.klaar.pk).update(pickup_date=za_9)
        Order.objects.filter(pk=self.losse.pk).update(pickup_date=DI_12)
        self.assertEqual(self._samen(za_9, DI_12, True).order, self.losse)
        self.assertEqual(
            list(ScheduleRunException.objects.values_list("run_date", "samengevoegd_met")),
            [(VR_8, self.losse.pk)],
        )
        self.assertEqual(self._samen(za_9, DI_12, True).order, self.losse)
        self.assertEqual(ScheduleRunException.objects.count(), 1)
