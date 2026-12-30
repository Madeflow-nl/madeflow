"""De knoppen raken de eerste bestelling die nog te wijzigen is (koude blik bevinding 1, 29 sep 2026).

Op de afhaaldag ligt de bestelling van deze week vast en staat die van volgende week al
klaar. Eenmalig toevoegen, Sla over en Wijzig moeten dan die van volgende week raken, niet
de run daarna. FIXED_NOW woensdag 6 mei 2026 12:00, cutoff 18:00 + 2 dagen: 7 mei ligt
vast, 14 mei is te wijzigen tot 12 mei 18:00, `next_run_date` 21 mei.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

from recurring_orders.models import OrderSchedule
from recurring_orders.services.create import skip_next_run
from recurring_orders.services.extra_lines import add_extra_line
from recurring_orders.services.levering import eerstvolgende_levering, nieuwe_extra_landt_op
from recurring_orders.services.levering_preview import skip_preview
from recurring_orders.services.template_edit import update_template_lines
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class DoelTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.klaar.delete()
        self.vast = self._klaarstaand(date(2026, 5, 7))
        self.volgende = self._klaarstaand(date(2026, 5, 14))
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=date(2026, 5, 21))
        self.schedule.refresh_from_db()

    def test_levering_toont_de_vaste_en_richt_op_de_volgende(self) -> None:
        levering = eerstvolgende_levering(self.schedule)
        self.assertEqual(levering.order, self.vast)
        self.assertEqual(levering.state, "C")
        self.assertEqual(levering.doel, self.volgende)
        self.assertEqual(levering.doel_datum, date(2026, 5, 14))
        self.assertTrue(levering.doel_aan_te_vullen)
        self.assertEqual(nieuwe_extra_landt_op(self.schedule, levering), date(2026, 5, 14))

    def test_extra_landt_in_de_bestelling_van_volgende_week(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue"):
            extra = add_extra_line(self.schedule, self.croissant, 1, actor_user=self.user)
        self.assertEqual(extra.consumed_order, self.volgende)
        self.assertFalse(self.vast.lines.filter(product=self.croissant).exists())

    def test_sla_over_annuleert_de_bestelling_van_volgende_week(self) -> None:
        preview = skip_preview(self.schedule)
        self.assertEqual(preview["soort"], "vast")
        self.assertEqual(preview["vast_tekst"], "donderdag 07 mei")
        self.assertEqual(preview["datum_tekst"], "donderdag 14 mei")
        with patch("recurring_orders.services.create.enqueue"):
            skip_next_run(self.schedule, actor_user=self.user)
        self.vast.refresh_from_db()
        self.volgende.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(self.vast.status, "processing")
        self.assertEqual(self.volgende.status, "cancelled")
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 21))

    def test_wijzig_verandert_de_bestelling_van_volgende_week(self) -> None:
        update_template_lines(
            schedule=self.schedule,
            new_lines=[{"product_id": self.brood.pk, "quantity": 4}],
            actor_user=self.user,
        )
        self.assertEqual(self.volgende.lines.get(product=self.brood).quantity, 4)
        self.assertEqual(self.vast.lines.get(product=self.brood).quantity, 2)
