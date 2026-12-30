"""Hook-test voor de verhuisde correctie-module (service-test-coverage-conventie).

De volledige scenario-dekking staat in ``tests_daily_revenue_correction.py``; dit
bestand bewijst dat ``handle_order_cancellation_for_daily_revenue`` via het nieuwe
modulepad werkt (beide takken) en voldoet aan de ``tests_services*``-bestandsnaam
die de service-test-coverage-hook eist.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import DailyRevenue, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.daily_revenue_correction import handle_order_cancellation_for_daily_revenue
from products.models import Product


class HandleOrderCancellationModuleTests(MadeFlowTestCase):
    """handle_order_cancellation_for_daily_revenue via het nieuwe modulepad."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.target_date = date(2026, 3, 15)

    def _order(self) -> Order:
        order_dt = timezone.make_aware(datetime.combine(self.target_date, datetime.min.time()))
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=order_dt,
            completed_at=order_dt,
            pickup_date=self.target_date,
            pickup_location=self.location,
            total=Decimal("7.63"),
            total_tax=Decimal("0.63"),
            payment_method="mollie",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("7.00"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.63"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def test_before_sync_recalculates_no_correction(self) -> None:
        """Scenario 1: dagomzet nog niet gesynct -> herberekenen, geen correctie-record."""
        order1 = self._order()
        self._order()
        generate_daily_revenue(self.tenant, self.target_date)
        order1.refresh_from_db()

        result = handle_order_cancellation_for_daily_revenue(order1)

        assert result is None
        order1.refresh_from_db()
        assert order1.daily_revenue is None
        dr = DailyRevenue.objects.get(
            tenant=self.tenant, date=self.target_date, is_correction=False
        )
        assert dr.order_count == 1

    def test_after_sync_creates_negative_correction(self) -> None:
        """Scenario 2: dagomzet al gesynct -> negatieve correctie-DailyRevenue (pending)."""
        order = self._order()
        generate_daily_revenue(self.tenant, self.target_date)
        DailyRevenue.objects.filter(tenant=self.tenant, is_correction=False).update(
            accounting_sync_status="synced"
        )
        order.refresh_from_db()

        correction = handle_order_cancellation_for_daily_revenue(order)

        assert correction is not None
        assert correction.is_correction is True
        assert correction.total_incl_vat < 0
        assert correction.accounting_sync_status == "pending"

    def test_merge_orders_into_daily_revenue_adds_and_recomputes(self) -> None:
        """Vastloper-vangnet pad pending/failed: na-komende order erbij + herberekenen."""
        from orders.services.daily_revenue_correction import merge_orders_into_daily_revenue

        self._order()
        generate_daily_revenue(self.tenant, self.target_date)
        dr = DailyRevenue.objects.get(
            tenant=self.tenant, date=self.target_date, is_correction=False
        )
        late = self._order()  # na-komend, ongekoppeld

        merge_orders_into_daily_revenue(dr, [late])

        dr.refresh_from_db()
        assert dr.order_count == 2
        late.refresh_from_db()
        assert late.daily_revenue_id == dr.pk

    def test_create_daily_revenue_plus_correction_is_positive_pending(self) -> None:
        """Vastloper-vangnet pad synced/failed_permanent: positieve correctie-DR (pending)."""
        from orders.services.daily_revenue_correction import create_daily_revenue_plus_correction

        self._order()
        generate_daily_revenue(self.tenant, self.target_date)
        dr = DailyRevenue.objects.get(
            tenant=self.tenant, date=self.target_date, is_correction=False
        )
        late = self._order()

        correction = create_daily_revenue_plus_correction(dr, [late])

        assert correction.is_correction is True
        assert correction.total_incl_vat > 0
        assert correction.order_count == 1
        assert correction.accounting_sync_status == "pending"
        late.refresh_from_db()
        assert late.daily_revenue_id == correction.pk
