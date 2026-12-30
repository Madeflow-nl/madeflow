"""Ligt vast (ADR-0021): één antwoord onder het slot voor herberekenen, annuleren en wijzigen."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import (
    AccountingConfig,
    AccountingDelivery,
    DailyRevenue,
    Order,
    OrderLine,
    PickupLocation,
)
from orders.services.accounting_entries import (
    HOLD_FIXED,
    HOLD_FREE,
    HOLD_UNDECIDED,
    daily_revenue_hold_state,
    hold_daily_revenue,
    lock_daily_revenues,
    record_entry,
)
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.daily_revenue_correction import (
    handle_order_cancellation_for_daily_revenue,
    handle_order_lines_added_for_daily_revenue,
)
from products.models import Product

DAG = date(2026, 3, 15)


class HoldBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        AccountingConfig.objects.create(tenant=self.tenant, provider="exact", list_from=DAG)

    def _order(self) -> Order:
        moment = timezone.make_aware(datetime.combine(DAG, datetime.min.time()))
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=moment,
            completed_at=moment,
            pickup_date=DAG,
            pickup_location=self.location,
            total=Decimal("7.63"),
            total_tax=Decimal("0.63"),
            payment_method="mollie",
        )
        self._line(order)
        return order

    def _line(self, order: Order) -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("7.00"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.63"),
            tax_rate=Decimal("0.0900"),
        )

    def _day(self, orders: int = 2) -> tuple[DailyRevenue, list[Order]]:
        made = [self._order() for _ in range(orders)]
        row = generate_daily_revenue(self.tenant, DAG)[0]
        for order in made:
            order.refresh_from_db()
        return row, made

    def _attempt(self, row: DailyRevenue) -> None:
        """Eén verzendpoging voor deze dagomzet, zonder afloop (de status blijft wat hij was)."""
        entry = record_entry(row).entry
        assert entry is not None
        AccountingDelivery.objects.create(
            tenant=self.tenant, entry=entry, provider="exact", state="started", origin="night_run"
        )

    def _status(self, row: DailyRevenue, status: str) -> None:
        DailyRevenue.objects.filter(pk=row.pk).update(accounting_sync_status=status)


class HoldStateTests(HoldBase):
    def _state(self, row: DailyRevenue) -> str:
        with hold_daily_revenue(row.pk, self.tenant.pk) as hold:
            return hold.state

    def test_status_bepaalt_vast_vrij_of_onbeslist(self) -> None:
        row, _ = self._day()
        expected = {
            "pending": HOLD_FREE,
            "failed": HOLD_FREE,
            "out_of_scope": HOLD_FREE,
            "synced": HOLD_FIXED,
            "failed_permanent": HOLD_FIXED,
            "skipped": HOLD_UNDECIDED,
            "": HOLD_UNDECIDED,
        }
        for status, state in expected.items():
            with self.subTest(status=status):
                self._status(row, status)
                self.assertEqual(self._state(row), state)

    def test_alleen_lezen_van_boekingsgrens_wijzigt_geen_status(self) -> None:
        row, _ = self._day()
        self._status(row, "out_of_scope")
        row.refresh_from_db()
        self.assertEqual(daily_revenue_hold_state(row), HOLD_FREE)
        row.refresh_from_db()
        self.assertEqual(row.accounting_sync_status, "out_of_scope")
        self._attempt(row)
        self.assertEqual(daily_revenue_hold_state(row), HOLD_FIXED)

    def test_een_verzendpoging_maakt_vast_ook_bij_pending_of_failed(self) -> None:
        row, _ = self._day()
        self._attempt(row)
        for status in ("pending", "failed", "out_of_scope"):
            with self.subTest(status=status):
                self._status(row, status)
                self.assertEqual(self._state(row), HOLD_FIXED)

    def test_buiten_koppeling_doet_weer_mee_en_gaat_naar_pending(self) -> None:
        row, _ = self._day()
        self._status(row, "out_of_scope")
        self._state(row)
        row.refresh_from_db()
        self.assertEqual(row.accounting_sync_status, "pending")

    def test_rij_onder_het_slot_en_opnieuw_gelezen(self) -> None:
        row, _ = self._day()
        self._status(row, "synced")
        with CaptureQueriesContext(connection) as queries:
            with hold_daily_revenue(row.pk, self.tenant.pk) as hold:
                assert hold.row is not None
                self.assertEqual(hold.row.accounting_sync_status, "synced")
        if connection.features.has_select_for_update:
            self.assertTrue(any("FOR UPDATE" in q["sql"] for q in queries))

    def test_verdwenen_rij_en_rij_van_een_andere_bakkerij_geven_geen_rij(self) -> None:
        row, _ = self._day()
        with hold_daily_revenue(row.pk, self.tenant.pk + 999) as hold:
            self.assertIsNone(hold.row)
        with hold_daily_revenue(row.pk + 999, self.tenant.pk) as hold:
            self.assertIsNone(hold.row)

    def test_meer_rijen_gaan_in_oplopende_volgorde_op_slot(self) -> None:
        row, _ = self._day()
        other = DailyRevenue.objects.create(tenant=self.tenant, date=DAG, is_correction=True)
        with CaptureQueriesContext(connection) as queries:
            lock_daily_revenues([other.pk, None, row.pk, other.pk])
        self.assertEqual(len(queries), 1)
        self.assertIn("ORDER BY", queries[0]["sql"])
        lock_daily_revenues([None])


class ThreePlacesTests(HoldBase):
    def _cancel_with_attempt(self, status: str) -> None:
        row, orders = self._day()
        self._attempt(row)
        self._status(row, status)
        correction = handle_order_cancellation_for_daily_revenue(orders[0])
        assert correction is not None
        self.assertTrue(correction.is_correction)
        self.assertEqual(correction.total_incl_vat, Decimal("-7.63"))
        row.refresh_from_db()
        self.assertEqual(row.order_count, 2)

    def test_annuleren_met_verzendpoging_geeft_een_correctie_bij_pending(self) -> None:
        self._cancel_with_attempt("pending")

    def test_annuleren_met_mislukte_verzendpoging_geeft_een_correctie(self) -> None:
        self._cancel_with_attempt("failed")

    def test_regels_erbij_met_verzendpoging_geeft_een_correctie(self) -> None:
        row, orders = self._day()
        self._attempt(row)
        line = self._line(orders[0])
        correction = handle_order_lines_added_for_daily_revenue(orders[0], [line])
        assert correction is not None
        self.assertEqual(correction.lines_excl_vat, Decimal("7.00"))
        row.refresh_from_db()
        self.assertEqual(row.total_excl_vat, Decimal("14.00"))

    def test_nakomer_met_verzendpoging_geeft_een_plus_correctie(self) -> None:
        row, _ = self._day()
        self._attempt(row)
        self._order()
        made = generate_daily_revenue(self.tenant, DAG)
        self.assertEqual(len(made), 1)
        self.assertTrue(made[0].is_correction)
        row.refresh_from_db()
        self.assertEqual(row.order_count, 2)

    def test_lege_dag_buiten_koppeling_met_nakomer_wordt_weer_aangeboden(self) -> None:
        row, _ = self._day()
        self._status(row, "out_of_scope")
        self._order()
        made = generate_daily_revenue(self.tenant, DAG)
        self.assertEqual([m.pk for m in made], [row.pk])
        row.refresh_from_db()
        self.assertEqual((row.order_count, row.accounting_sync_status), (3, "pending"))

    def test_onbekende_status_doet_per_plek_wat_hij_deed(self) -> None:
        row, orders = self._day()
        self._status(row, "skipped")
        self._order()
        self.assertEqual(generate_daily_revenue(self.tenant, DAG), [])
        line = self._line(orders[0])
        self.assertIsNone(handle_order_lines_added_for_daily_revenue(orders[0], [line]))
        row.refresh_from_db()
        self.assertEqual(row.total_excl_vat, Decimal("14.00"))
        # Annuleren herberekende bij een onbekende status en doet dat nog.
        self.assertIsNone(handle_order_cancellation_for_daily_revenue(orders[1]))
        row.refresh_from_db()
        self.assertEqual(row.order_count, 1)

    def test_tweede_annulering_van_dezelfde_bestelling_geeft_geen_tweede_correctie(self) -> None:
        row, orders = self._day()
        self._status(row, "synced")
        # Twee processen lazen de bestelling vóór de eerste annulering klaar was.
        stale = Order.objects.get(pk=orders[0].pk)
        self.assertIsNotNone(handle_order_cancellation_for_daily_revenue(orders[0]))
        self.assertIsNone(handle_order_cancellation_for_daily_revenue(stale))
        self.assertEqual(DailyRevenue.objects.filter(is_correction=True).count(), 1)
