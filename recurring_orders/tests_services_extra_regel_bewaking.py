"""Direct op `extra_regel_bewaking`: extra's volgen hun orderregel (koude blik ronde 4, #1).

Het gedrag via de echte paden (Mijn bestellingen, balie, Sla over) staat in
`tests_services_levering_ronde4.ExtraVolgtZijnRegelTests`.
"""

from __future__ import annotations

from unittest.mock import patch

from core.models import ActivityLog
from recurring_orders.models import ScheduleExtraLine
from recurring_orders.services.extra_regel_bewaking import (
    eigen_regelwijziging,
    log_extra_gevolgd,
    regel_verlaagd,
    regel_verwijderd,
)
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

_ENQUEUE_EXTRA = "notifications.email_queue.enqueue.enqueue"


class RegelVerlaagdTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        with patch(_ENQUEUE_EXTRA):
            self.oud = self._voeg_toe(self.croissant, 2)
        # Een tweede extra op dezelfde regel, zoals na een tweede keer toevoegen.
        self.nieuw = ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.croissant,
            quantity=1,
            created_by_actor="customer",
            consumed_at=self.oud.consumed_at,
            consumed_order=self.klaar,
            consumed_order_line=self.oud.consumed_order_line,
        )
        assert self.oud.consumed_order_line_id is not None
        self.regel_id: int = self.oud.consumed_order_line_id

    def test_nieuwste_extra_eerst(self) -> None:
        regel_verlaagd(self.regel_id, 3, 1)
        self.oud.refresh_from_db()
        self.nieuw.refresh_from_db()
        self.assertIsNone(self.nieuw.consumed_order)
        self.assertEqual(self.oud.quantity, 1)
        self.assertEqual(self.oud.consumed_order_id, self.klaar.pk)
        acties = set(ActivityLog.objects.for_tenant(self.tenant).values_list("action", flat=True))
        self.assertIn("recurring_extra_removed_by_order_edit", acties)
        self.assertIn("recurring_extra_reduced_by_order_edit", acties)

    def test_verhoging_verandert_niets(self) -> None:
        regel_verlaagd(self.regel_id, 3, 5)
        self.oud.refresh_from_db()
        self.assertEqual(self.oud.quantity, 2)

    def test_binnen_eigen_regelwijziging_kijkt_hij_niet_mee(self) -> None:
        with eigen_regelwijziging():
            regel_verlaagd(self.regel_id, 3, 0)
            regel_verwijderd(self.regel_id)
        self.oud.refresh_from_db()
        self.nieuw.refresh_from_db()
        self.assertEqual(self.oud.consumed_order_id, self.klaar.pk)
        self.assertEqual(self.nieuw.consumed_order_id, self.klaar.pk)

    def test_verwijderd_maakt_alle_extras_van_de_regel_los(self) -> None:
        regel_verwijderd(self.regel_id)
        self.assertFalse(
            ScheduleExtraLine.objects.for_tenant(self.tenant)
            .filter(consumed_order=self.klaar)
            .exists()
        )

    def test_log_extra_gevolgd_noemt_ordernummer_en_aantal(self) -> None:
        log_extra_gevolgd(self.oud, "recurring_extra_reduced_by_order_edit", 1)
        log = ActivityLog.objects.for_tenant(self.tenant).get(
            action="recurring_extra_reduced_by_order_edit"
        )
        self.assertEqual(log.changes["eraf"], 1)
        self.assertEqual(log.changes["order_number"], self.klaar.order_number or "")
