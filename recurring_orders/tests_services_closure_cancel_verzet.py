"""Sluiting en een verzette bestelling: de echte leverdag telt, niet de ritmedag.

Basis `_ExtraInOrderBase`: klok wo 6 mei 2026, klaarstaand vr 8 mei.
"""

from __future__ import annotations

from datetime import date

from announcements.models import Announcement
from orders.models import Order
from recurring_orders.models import ScheduleOrderLink
from recurring_orders.services.closure_cancel import cancel_recurring_orders_in_closure
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

DI_5 = date(2026, 5, 5)
VR_8 = date(2026, 5, 8)
DI_12 = date(2026, 5, 12)


class SluitingNaVerzettenTests(_ExtraInOrderBase):
    def _na_sluiting(self, *, ritmedag: date, leverdag: date, dicht: date) -> str:
        ScheduleOrderLink.objects.filter(order=self.klaar).update(run_date=ritmedag)
        Order.objects.filter(pk=self.klaar.pk).update(pickup_date=leverdag)
        Announcement.objects.create(
            tenant=self.tenant,
            title="Dicht",
            body="",
            start_date=dicht,
            end_date=dicht,
            blocks_orders=True,
            is_active=True,
        )
        cancel_recurring_orders_in_closure(self.tenant)
        self.klaar.refresh_from_db()
        return str(self.klaar.status)

    def test_ritmedag_voorbij_leverdag_gaat_dicht_vervalt(self) -> None:
        self.assertEqual(self._na_sluiting(ritmedag=DI_5, leverdag=DI_12, dicht=DI_12), "cancelled")

    def test_al_geleverd_voor_de_ritmedag_blijft_staan(self) -> None:
        self.assertEqual(self._na_sluiting(ritmedag=VR_8, leverdag=DI_5, dicht=DI_5), "processing")

    def test_alleen_de_oude_ritmedag_dicht_blijft_staan(self) -> None:
        self.assertEqual(self._na_sluiting(ritmedag=VR_8, leverdag=DI_12, dicht=VR_8), "processing")
