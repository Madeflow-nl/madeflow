"""Tests voor `recurring_orders.services.levering`: welke levering een knop raakt.

FIXED_NOW = woensdag 6 mei 2026 12:00. Cutoff 18:00 + 2 dagen: een afhaal op
vrijdag 8 mei is nog te wijzigen tot woensdag 6 mei 18:00, een afhaal op
donderdag 7 mei ligt al vast.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory
from recurring_orders.models import OrderSchedule, ScheduleOrderLink
from recurring_orders.services.levering import (
    Levering,
    eerstvolgende_levering,
    leveringen_voor,
    nieuwe_extra_landt_op,
    wijzigen_tot,
)


class _LeveringBase(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 2
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.schedule = self._schedule(self.tenant, self.customer, next_run=date(2026, 5, 15))

    def _schedule(self, tenant: Tenant, customer: Customer, *, next_run: date) -> OrderSchedule:
        return OrderSchedule.objects.create(
            tenant=tenant,
            customer=customer,
            frequency="weekly",
            start_date=next_run,
            next_run_date=next_run,
            created_by_tenant=True,
        )

    def _klaar(
        self,
        run_date: date,
        *,
        schedule: OrderSchedule | None = None,
        status: str = "processing",
        payment_method: str = "on_account",
        pickup: date | None = None,
    ) -> Order:
        schedule = schedule or self.schedule
        order = Order.objects.create(
            tenant=schedule.tenant,
            customer=schedule.customer,
            status=status,
            payment_method=payment_method,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=pickup or run_date,
            pickup_location=self.location,
        )
        ScheduleOrderLink.objects.create(schedule=schedule, order=order, run_date=run_date)
        return order


class EerstvolgendeLeveringTests(_LeveringBase):
    def test_niets_klaar_geeft_de_geplande_run(self) -> None:
        levering = eerstvolgende_levering(self.schedule)
        self.assertIsNone(levering.order)
        self.assertEqual(levering.datum, date(2026, 5, 15))
        self.assertEqual(levering.state, "A")
        self.assertEqual(levering.volgende_run, date(2026, 5, 15))

    def test_klaar_voor_cutoff_is_te_wijzigen(self) -> None:
        order = self._klaar(date(2026, 5, 8))
        levering = eerstvolgende_levering(self.schedule)
        self.assertEqual(levering.order, order)
        self.assertEqual(levering.datum, date(2026, 5, 8))
        self.assertTrue(levering.te_wijzigen)
        self.assertTrue(levering.aan_te_vullen)
        self.assertEqual(levering.state, "B")
        self.assertEqual(
            levering.wijzigen_tot,
            timezone.make_aware(datetime(2026, 5, 6, 18, 0)),
        )

    def test_klaar_na_cutoff_ligt_vast(self) -> None:
        self._klaar(date(2026, 5, 7))
        levering = eerstvolgende_levering(self.schedule)
        self.assertFalse(levering.te_wijzigen)
        self.assertEqual(levering.state, "C")

    def test_geannuleerde_order_telt_niet(self) -> None:
        self._klaar(date(2026, 5, 8), status="cancelled")
        levering = eerstvolgende_levering(self.schedule)
        self.assertIsNone(levering.order)
        self.assertEqual(levering.state, "A")

    def test_online_betaald_is_niet_via_de_kaart_aan_te_vullen(self) -> None:
        self._klaar(date(2026, 5, 8), payment_method="mollie")
        levering = eerstvolgende_levering(self.schedule)
        self.assertTrue(levering.te_wijzigen)
        self.assertFalse(levering.aan_te_vullen)

    def test_twee_klaar_kiest_de_eerstvolgende_afhaaldag(self) -> None:
        # Een order voor de run van 8 mei die de bakker naar 12 mei verzette, en
        # een order voor de run van 9 mei op zijn eigen dag: 9 mei komt eerst.
        self._klaar(date(2026, 5, 8), pickup=date(2026, 5, 12))
        eerst = self._klaar(date(2026, 5, 9))
        levering = eerstvolgende_levering(self.schedule)
        self.assertEqual(levering.order, eerst)

    def test_klaarstaande_na_de_geplande_run_wint_niet(self) -> None:
        # Verzet naar na de volgende geplande run: dan is die geplande run eerder.
        self._klaar(date(2026, 5, 8), pickup=date(2026, 5, 20))
        levering = eerstvolgende_levering(self.schedule)
        self.assertIsNone(levering.order)
        self.assertEqual(levering.datum, date(2026, 5, 15))

    def test_order_van_een_andere_tenant_telt_niet(self) -> None:
        andere = Tenant.objects.create(name="Andere", slug="andere-levering")
        PriceCategory.objects.create(tenant=andere, slug="retail")
        klant = Customer.objects.create(tenant=andere, name="Ander")
        vreemd = self._schedule(andere, klant, next_run=date(2026, 5, 15))
        self._klaar(date(2026, 5, 8), schedule=vreemd)
        self.assertIsNone(eerstvolgende_levering(self.schedule).order)


class WijzigenTotTests(_LeveringBase):
    def test_zelfde_moment_als_is_cutoff_passed(self) -> None:
        from orders.services.cutoff import is_cutoff_passed

        tot = wijzigen_tot(date(2026, 5, 8), time(18, 0), 2)
        assert tot is not None
        vlak_ervoor = timezone.localtime(tot) - timedelta(minutes=1)
        self.assertFalse(is_cutoff_passed(date(2026, 5, 8), vlak_ervoor, time(18, 0), 2))
        self.assertTrue(is_cutoff_passed(date(2026, 5, 8), timezone.localtime(tot), time(18, 0), 2))

    def test_zonder_cutoff_tijd_geen_grens(self) -> None:
        self.assertIsNone(wijzigen_tot(date(2026, 5, 8), None, 2))


class LeveringenVoorTests(_LeveringBase):
    def test_bulk_gelijk_aan_los(self) -> None:
        self._klaar(date(2026, 5, 8))
        tweede = self._schedule(self.tenant, self.customer, next_run=date(2026, 5, 20))
        schedules = [self.schedule, tweede]
        bulk = leveringen_voor(schedules, self.tenant)
        self.assertEqual(bulk[self.schedule.pk], eerstvolgende_levering(self.schedule))
        self.assertEqual(bulk[tweede.pk], eerstvolgende_levering(tweede))

    def test_bulk_is_een_query_ongeacht_aantal(self) -> None:
        schedules = [
            self._schedule(self.tenant, self.customer, next_run=date(2026, 5, 15)) for _ in range(5)
        ]
        for schedule in schedules:
            self._klaar(date(2026, 5, 8), schedule=schedule)
        # 2 = de links plus de overgeslagen dagen (COMMIT_18), voor alle schedules samen.
        with self.assertNumQueries(2):
            result = leveringen_voor(schedules, self.tenant)
        self.assertEqual(len(result), 5)
        self.assertIsInstance(result[schedules[0].pk], Levering)


class NieuweExtraLandtOpTests(_LeveringBase):
    def test_b_landt_in_de_klaarstaande_bestelling(self) -> None:
        self._klaar(date(2026, 5, 8))
        levering = eerstvolgende_levering(self.schedule)
        self.assertEqual(nieuwe_extra_landt_op(self.schedule, levering), date(2026, 5, 8))

    def test_c_landt_bij_de_volgende_run(self) -> None:
        self._klaar(date(2026, 5, 7))
        levering = eerstvolgende_levering(self.schedule)
        self.assertEqual(nieuwe_extra_landt_op(self.schedule, levering), date(2026, 5, 15))

    def test_bekende_datum_kost_geen_query(self) -> None:
        levering = eerstvolgende_levering(self.schedule)
        with self.assertNumQueries(0):
            dag = nieuwe_extra_landt_op(self.schedule, levering, gaat_mee_met=date(2026, 5, 15))
        self.assertEqual(dag, date(2026, 5, 15))
