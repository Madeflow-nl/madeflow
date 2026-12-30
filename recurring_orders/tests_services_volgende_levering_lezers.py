"""Lezers tonen de echte volgende levering, geen overgeslagen dag (koude blik Fase B, 8).

`_ExtraInOrderBase`: wekelijks vanaf vr 15 mei; de klaarstaande van vr 8 mei halen we weg, zodat
vr 15 mei de volgende is, en die slaan we over.
"""

from __future__ import annotations

from datetime import date

from core.models.audit_log import ActorType
from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

VR_15, VR_22 = date(2026, 5, 15), date(2026, 5, 22)


class VolgendeLeveringLezersTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.klaar.delete()
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=VR_15,
            soort=SOORT_OVERSLAAN,
            regels=[],
            created_by_actor=ActorType.CUSTOMER,
        )
        self.assertEqual(self.schedule.next_run_date, VR_15)

    def test_backoffice_wijzigformulier(self) -> None:
        from recurring_orders.services.wijzig_formulier import wijzig_formulier

        self.assertEqual(wijzig_formulier(self.schedule)["volgende_keer"], "2026-05-22")

    def test_eerste_levering_voor_de_wijzigmail(self) -> None:
        from recurring_orders.services.vaste_bestelling_wijzig import eerste_levering

        self.assertEqual(eerste_levering(self.schedule), VR_22)

    def test_serializer_geeft_volgende_levering(self) -> None:
        from recurring_orders.serializers import OrderScheduleSerializer

        data = OrderScheduleSerializer(self.schedule).data
        self.assertEqual(data["volgende_levering"], "2026-05-22")
        self.assertEqual(data["next_run_date"], "2026-05-15")
