"""komende_leveringen: de agenda van een klant (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_19).

Basis `_ExtraInOrderBase` (klok wo 6 mei 12:00, besteltijd 2 dagen 18:00): wekelijks 2x Brood
vanaf vr 15 mei, klaarstaand vr 8 mei (nog te wijzigen tot wo 6 mei 18:00).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.models.audit_log import ActorType
from customers.models import Customer
from orders.models import Order
from recurring_orders.models import (
    SOORT_AFWIJKEND,
    SOORT_OVERSLAAN,
    ScheduleRunException,
)
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase
from shop.services.agenda import komende_leveringen

VR_8, VR_15, VR_22, VR_29 = (
    date(2026, 5, 8),
    date(2026, 5, 15),
    date(2026, 5, 22),
    date(2026, 5, 29),
)


class _AgendaBase(_ExtraInOrderBase):
    def _agenda(self, customer: Customer | None = None) -> list[tuple[date, str]]:
        return [
            (r.datum, r.soort) for r in komende_leveringen(customer or self.customer, self.tenant)
        ]

    def _uitzondering(
        self, dag: date, soort: str, regels: list[dict[str, Any]] | None = None
    ) -> None:
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=dag,
            soort=soort,
            regels=regels or [],
            created_by_actor=ActorType.CUSTOMER,
        )

    def _los(self, dag: date) -> Order:
        order = self._order(dag)
        self._regel(order, self.croissant, 1, Decimal("2.00"))
        return order


class AgendaTests(_AgendaBase):
    def test_klaarstaand_en_gepland(self) -> None:
        self.assertEqual(
            self._agenda(),
            [(VR_8, "klaarstaand"), (VR_15, "gepland"), (VR_22, "gepland"), (VR_29, "gepland")],
        )
        rij = komende_leveringen(self.customer, self.tenant)[1]
        self.assertEqual([(r.naam, r.aantal) for r in rij.regels], [("Brood", 2)])
        self.assertEqual(rij.status_label, "Gepland")
        self.assertTrue(rij.te_wijzigen)

    def test_vast_na_de_deadline(self) -> None:
        self.klaar.delete()
        self._klaarstaand(date(2026, 5, 7))
        rijen = komende_leveringen(self.customer, self.tenant)
        self.assertEqual((rijen[0].soort, rijen[0].status_label), ("vast", "Ligt vast"))
        self.assertFalse(rijen[0].te_wijzigen)

    def test_los_en_vast_op_dezelfde_dag_zijn_twee_rijen(self) -> None:
        los = self._los(VR_8)
        rijen = komende_leveringen(self.customer, self.tenant)
        op_8 = [(r.soort, r.order) for r in rijen if r.datum == VR_8]
        self.assertEqual(op_8, [("los", los), ("klaarstaand", self.klaar)])

    def test_afwijkend_en_overgeslagen(self) -> None:
        self._uitzondering(VR_15, SOORT_OVERSLAAN)
        self._uitzondering(
            VR_22,
            SOORT_AFWIJKEND,
            [
                {
                    "product_id": self.croissant.pk,
                    "quantity": 5,
                    "selected_options": [],
                    "custom_text": None,
                }
            ],
        )
        rijen = {r.datum: r for r in komende_leveringen(self.customer, self.tenant)}
        self.assertEqual(rijen[VR_15].soort, "overgeslagen")
        self.assertEqual(rijen[VR_22].soort, "afwijkend")
        self.assertEqual([(r.naam, r.aantal) for r in rijen[VR_22].regels], [("Croissant", 5)])

    def test_querytelling_hangt_niet_af_van_het_aantal_leveringen(self) -> None:
        with CaptureQueriesContext(connection) as weinig:
            komende_leveringen(self.customer, self.tenant)
        self._los(VR_15)
        self._los(VR_22)
        self._uitzondering(VR_22, SOORT_OVERSLAAN)
        self._uitzondering(
            VR_29,
            SOORT_AFWIJKEND,
            [
                {
                    "product_id": self.croissant.pk,
                    "quantity": 5,
                    "selected_options": [],
                    "custom_text": None,
                }
            ],
        )
        with CaptureQueriesContext(connection) as veel:
            komende_leveringen(self.customer, self.tenant, per_afspraak=8)
        # Eén extra query mag: de productnamen van de afwijkende levering (nu er een is).
        self.assertLessEqual(
            len(veel), len(weinig) + 1, [q["sql"][:80] for q in veel.captured_queries]
        )

    def test_querytelling_klaarstaande_met_extras_blijft_vast(self) -> None:
        """Koude blik ronde 3, bevinding 3: het pad van prod (klaarstaand plus extra) meten."""
        from recurring_orders.services.extra_lines import add_extra_line

        with CaptureQueriesContext(connection) as een:
            komende_leveringen(self.customer, self.tenant)
        add_extra_line(self.schedule, self.croissant, 1, actor_user=self.user)
        tweede = self._klaarstaand(VR_15)
        self._regel(tweede, self.croissant, 3, Decimal("2.00"))
        with CaptureQueriesContext(connection) as meer:
            rijen = komende_leveringen(self.customer, self.tenant)
        self.assertEqual(len(meer), len(een), [q["sql"][:90] for q in meer.captured_queries])
        self.assertEqual(sum(1 for r in rijen if r.extra_regels), 1)
