"""komende_leveringen: randgevallen (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_19).

Zie `tests_services_agenda` voor de basis; hier pauze, annuleren, twee vaste bestellingen
en de grens met andere klanten en tenants.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from customers.models import Customer
from orders.models import Order
from recurring_orders.models import OrderSchedule
from shop.services.agenda import komende_leveringen
from shop.tests_services_agenda import VR_8, VR_15, VR_22, VR_29, _AgendaBase


class AgendaRandgevallenTests(_AgendaBase):
    def test_geannuleerde_levering_is_overgeslagen(self) -> None:
        self.klaar.status = "cancelled"
        self.klaar.save(update_fields=["status"])
        self.assertEqual(self._agenda()[0], (VR_8, "overgeslagen"))

    def test_gepauzeerd(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            paused_until=VR_22, next_run_date=VR_29
        )
        self.assertEqual(
            self._agenda(),
            [
                (VR_8, "klaarstaand"),
                (VR_15, "gepauzeerd"),
                (VR_22, "gepauzeerd"),
                (VR_29, "gepland"),
            ],
        )

    def test_twee_vaste_bestellingen(self) -> None:
        tweede = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template=self.schedule.template,
            template_order=self._order(date(2026, 4, 28)),
            frequency="weekly",
            start_date=date(2026, 5, 12),
            next_run_date=date(2026, 5, 12),
            created_by_tenant=True,
        )
        rijen = komende_leveringen(self.customer, self.tenant)
        per = {s: [r.datum for r in rijen if r.schedule == s] for s in (self.schedule, tweede)}
        self.assertEqual(len(per[self.schedule]), 4)
        self.assertEqual(
            per[tweede], [date(2026, 5, 12), date(2026, 5, 19), date(2026, 5, 26), date(2026, 6, 2)]
        )

    def test_andere_klant_en_andere_tenant_niet(self) -> None:
        ander = Customer.objects.create(tenant=self.tenant, name="Ander", email="a@x.nl")
        self.assertEqual(self._agenda(ander), [])
        Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("1.00"),
            fulfilment_type="pickup",
            pickup_date=VR_8,
        )
        self.assertEqual(komende_leveringen(self.other_customer, self.tenant), [])

    def test_verzette_levering_kost_geen_geplande_rij(self) -> None:
        """Een verzette bestelling bezet twee dagen, maar telt als één levering."""
        from recurring_orders.models import ScheduleOrderLink

        ScheduleOrderLink.objects.filter(order=self.klaar).update(run_date=VR_15)
        self.assertEqual(
            [(r.datum, r.soort) for r in komende_leveringen(self.customer, self.tenant)],
            [
                (VR_8, "klaarstaand"),
                (VR_22, "gepland"),
                (VR_29, "gepland"),
                (date(2026, 6, 5), "gepland"),
            ],
        )

    def test_door_de_generator_gepasseerde_overgeslagen_dag_blijft_zichtbaar(self) -> None:
        from django.utils import timezone

        from core.models.audit_log import ActorType
        from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException

        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=VR_15,
            soort=SOORT_OVERSLAAN,
            regels=[],
            created_by_actor=ActorType.CUSTOMER,
            afgehandeld_op=timezone.now(),
        )
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=VR_22)
        rijen = [(r.datum, r.soort) for r in komende_leveringen(self.customer, self.tenant)]
        self.assertIn((VR_15, "overgeslagen"), rijen)
