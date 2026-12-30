"""Bezorg-herhalingen hebben ook een klant-cutoff (koude blik bevinding 2, 29 sep 2026).

Een herhaal-bezorgorder heeft `pickup_date` None; `OrderEditService.can_edit` slaat de
cutoff dan over. De levering-knoppen mogen een bezorging na de cutoff (of onderweg) niet
meer raken. FIXED_NOW woensdag 6 mei 2026 12:00, cutoff 18:00 + 2 dagen.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from orders.models import Order
from recurring_orders.models import ScheduleOrderLink
from recurring_orders.services.extra_in_order import BestellingLigtVastError
from recurring_orders.services.levering import eerstvolgende_levering, levering_te_wijzigen
from recurring_orders.services.stop_levering import annuleer_klaarstaande_bij_stop
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class BezorgCutoffTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.klaar.delete()

    def _bezorging(self, dag: date) -> Order:
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "payment_method": "on_account",
            "order_date": timezone.now(),
            "total": Decimal("10.00"),
            "fulfilment_type": "delivery",
            "delivery_date": dag,
            "pickup_date": None,
        }
        order = Order.objects.create(**velden)
        self._regel(order, self.brood, 2, Decimal("5.00"))
        ScheduleOrderLink.objects.create(schedule=self.schedule, order=order, run_date=dag)
        return order

    def test_bezorging_voor_de_cutoff_is_te_wijzigen(self) -> None:
        self.assertTrue(levering_te_wijzigen(self._bezorging(date(2026, 5, 8))))

    def test_bezorging_na_de_cutoff_ligt_vast(self) -> None:
        self.assertFalse(levering_te_wijzigen(self._bezorging(date(2026, 5, 7))))

    def test_bezorging_vandaag_ligt_vast(self) -> None:
        order = self._bezorging(date(2026, 5, 6))
        levering = eerstvolgende_levering(self.schedule)
        self.assertEqual(levering.order, order)
        self.assertEqual(levering.state, "C")

    def test_wijzigen_tot_voor_een_bezorging(self) -> None:
        self._bezorging(date(2026, 5, 8))
        levering = eerstvolgende_levering(self.schedule)
        assert levering.wijzigen_tot is not None
        self.assertEqual(timezone.localtime(levering.wijzigen_tot).date(), date(2026, 5, 6))

    def test_extra_niet_in_een_bezorging_na_de_cutoff(self) -> None:
        order = self._bezorging(date(2026, 5, 7))
        with (
            patch("notifications.email_queue.enqueue.enqueue"),
            patch("recurring_orders.services.extra_lines.enqueue"),
        ):
            from recurring_orders.services.extra_lines import add_extra_line

            extra = add_extra_line(self.schedule, self.croissant, 1, actor_user=self.user)
        self.assertIsNone(extra.consumed_order)
        self.assertFalse(order.lines.filter(product=self.croissant).exists())

    def test_grendel_weigert_een_bezorging_na_de_cutoff(self) -> None:
        from recurring_orders.services.extra_in_order import _vergrendel

        order = self._bezorging(date(2026, 5, 7))
        with self.assertRaises(BestellingLigtVastError):
            _vergrendel(self.schedule, order)

    def test_stoppen_laat_een_bezorging_na_de_cutoff_staan(self) -> None:
        order = self._bezorging(date(2026, 5, 7))
        annuleer_klaarstaande_bij_stop(self.schedule, self.user)
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    def test_pauzeren_laat_een_bezorging_na_de_cutoff_staan(self) -> None:
        from recurring_orders.services.create import pause_schedule

        order = self._bezorging(date(2026, 5, 7))
        with patch("recurring_orders.services.create.enqueue"):
            pause_schedule(self.schedule, until_date=date(2026, 5, 23), actor_user=self.user)
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")
