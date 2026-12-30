"""Overgeslagen leveringen tellen nergens als "volgende" (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_18).

`_ExtraInOrderBase`: wekelijks 2x Brood, next_run vr 15 mei; klaarstaande van 8 mei weg.
Uitzondering overslaan op vr 15 mei.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

from core.models.audit_log import ActorType
from recurring_orders.models import SOORT_AFWIJKEND, SOORT_OVERSLAAN, ScheduleRunException
from recurring_orders.services.bakker_overzicht import bakker_overzicht
from recurring_orders.services.extra_lines import extra_gaat_mee_met
from recurring_orders.services.levering import eerstvolgende_levering, leveringen_voor
from recurring_orders.services.levering_preview import pauze_preview
from recurring_orders.services.overgeslagen import (
    overgeslagen_dagen,
    overgeslagen_per_schedule,
    volgende_niet_overgeslagen,
    zet_overgeslagen,
)
from recurring_orders.services.schedule_state import schedule_run_label
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

VR_15 = date(2026, 5, 15)
VR_22 = date(2026, 5, 22)


class OvergeslagenTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.klaar.delete()
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=VR_15,
            soort=SOORT_OVERSLAAN,
            created_by_actor=ActorType.CUSTOMER,
        )

    def test_volgende_levering_slaat_de_overgeslagen_dag_over(self) -> None:
        self.assertEqual(eerstvolgende_levering(self.schedule).datum, VR_22)
        self.assertEqual(
            leveringen_voor([self.schedule], self.tenant)[self.schedule.pk].datum, VR_22
        )
        self.assertEqual(self.schedule.volgende_levering, VR_22)
        self.assertIn("volgende 22-05-2026", schedule_run_label(self.schedule, "Wekelijks"))

    def test_extra_gaat_naar_de_volgende_die_doorgaat(self) -> None:
        self.assertEqual(extra_gaat_mee_met(self.schedule), VR_22)

    def test_sla_over_slaat_niet_dubbel_over(self) -> None:
        from recurring_orders.services.create import skip_next_run

        with patch("recurring_orders.services.create.enqueue"):
            skip_next_run(self.schedule, actor_user=self.user)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.volgende_levering, date(2026, 5, 29))

    def test_pauze_preview_noemt_de_al_overgeslagen_dag_niet(self) -> None:
        preview = pauze_preview(self.schedule, VR_22)
        self.assertEqual(preview["ook_niet"], ["vrijdag 22 mei"])

    def test_bakker_ziet_de_uitzonderingen(self) -> None:
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=date(2026, 5, 29),
            soort=SOORT_AFWIJKEND,
            regels=[
                {
                    "product_id": self.croissant.pk,
                    "quantity": 3,
                    "selected_options": [],
                    "custom_text": None,
                }
            ],
            created_by_actor=ActorType.CUSTOMER,
        )
        rijen = bakker_overzicht(self.schedule).uitzonderingen
        self.assertEqual(
            [(r.datum, r.label, r.regels) for r in rijen],
            [
                (VR_15, "overgeslagen", ""),
                (date(2026, 5, 29), "alleen deze keer anders", "3x Croissant"),
            ],
        )

    def test_andere_tenant_telt_niet(self) -> None:
        ScheduleRunException.objects.filter(schedule=self.schedule).update(tenant=self.other_tenant)
        self.assertEqual(overgeslagen_dagen(self.schedule), set())
        self.assertEqual(eerstvolgende_levering(self.schedule).datum, VR_15)

    def test_cache_scheelt_queries(self) -> None:
        zet_overgeslagen([self.schedule], self.tenant)
        with self.assertNumQueries(0):
            self.assertEqual(volgende_niet_overgeslagen(self.schedule, VR_15), VR_22)
        self.assertEqual(
            overgeslagen_per_schedule(self.tenant, [self.schedule.pk]), {self.schedule.pk: {VR_15}}
        )
