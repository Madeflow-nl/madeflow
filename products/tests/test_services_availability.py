"""Tests for the AvailabilityService."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import (
    DailyCapacityOverride,
    DoughPool,
    DoughPoolMember,
    PeriodCapacityLimit,
    Product,
)
from products.services.availability import (
    _lock_capacity_row,
    check_and_reserve,
    get_availability,
    get_bulk_availability,
    get_capacity,
    get_ordered_quantity_in_range,
    week_bounds,
)
from products.services.dough_layer import active_pool_id_for

DAY = date(2026, 4, 15)  # woensdag; week = ma 2026-04-13 .. zo 2026-04-19
WEEK_MON = date(2026, 4, 13)
WEEK_SUN = date(2026, 4, 19)


class _OrderHelperMixin:
    """Helper to create orders + lines in tests."""

    def _make_order(
        self,
        tenant: Tenant,
        customer: Customer,
        pickup_date: date = DAY,
        status: str = "processing",
        fulfilment_type: str = "pickup",
    ) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            pickup_date=pickup_date,
            status=status,
            fulfilment_type=fulfilment_type,
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

    def _make_delivery_order(
        self,
        tenant: Tenant,
        customer: Customer,
        delivery_date: date = DAY,
        status: str = "processing",
    ) -> Order:
        """Bezorg-order: datum in delivery_date, pickup_date is None."""
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            pickup_date=None,
            delivery_date=delivery_date,
            status=status,
            fulfilment_type="delivery",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

    def _make_line(
        self,
        order: Order,
        product: Product,
        quantity: int,
    ) -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=product,
            quantity=quantity,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1.00") * quantity,
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("0.09") * quantity,
        )


class GetCapacityTests(_OrderHelperMixin, MadeFlowTestCase):
    def test_no_capacity_returns_none(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        self.assertIsNone(get_capacity(product, DAY, self.tenant))

    def test_product_capacity(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=20)
        self.assertEqual(get_capacity(product, DAY, self.tenant), 20)

    def test_override_takes_precedence(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=20)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=5, tenant=self.tenant
        )
        self.assertEqual(get_capacity(product, DAY, self.tenant), 5)

    def test_variant_uses_parent_capacity(self) -> None:
        parent = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=20)
        variant = Product.objects.create(name="Brood groot", tenant=self.tenant, parent=parent)
        self.assertEqual(get_capacity(variant, DAY, self.tenant), 20)


class GetAvailabilityTests(_OrderHelperMixin, MadeFlowTestCase):
    def test_no_capacity_returns_none(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        self.assertIsNone(get_availability(product, DAY, self.tenant))

    def test_capacity_minus_ordered(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=20)
        order = self._make_order(self.tenant, self.customer)
        self._make_line(order, product, 14)
        self.assertEqual(get_availability(product, DAY, self.tenant), 6)

    def test_oversold_returns_zero(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=20)
        order = self._make_order(self.tenant, self.customer)
        self._make_line(order, product, 25)
        self.assertEqual(get_availability(product, DAY, self.tenant), 0)

    def test_variant_aggregation(self) -> None:
        """Parent cap=10, variant A=4, variant B=4, variant C=3 -> available=0."""
        parent = Product.objects.create(name="Desem", tenant=self.tenant, daily_capacity=10)
        va = Product.objects.create(name="Desem A", tenant=self.tenant, parent=parent)
        vb = Product.objects.create(name="Desem B", tenant=self.tenant, parent=parent)
        vc = Product.objects.create(name="Desem C", tenant=self.tenant, parent=parent)
        order = self._make_order(self.tenant, self.customer)
        self._make_line(order, va, 4)
        self._make_line(order, vb, 4)
        self._make_line(order, vc, 3)
        self.assertEqual(get_availability(parent, DAY, self.tenant), 0)

    def test_pending_orders_count(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        order = self._make_order(self.tenant, self.customer, status="pending")
        self._make_line(order, product, 3)
        self.assertEqual(get_availability(product, DAY, self.tenant), 7)

    def test_cancelled_orders_do_not_count(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        for status in ("cancelled", "failed", "refunded"):
            order = self._make_order(self.tenant, self.customer, status=status)
            self._make_line(order, product, 5)
        self.assertEqual(get_availability(product, DAY, self.tenant), 10)

    def test_counter_orders_count(self) -> None:
        """Kassa-orders (fulfilment_type=counter, status=processing) tellen mee."""
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        order = self._make_order(
            self.tenant,
            self.customer,
            status="processing",
            fulfilment_type="counter",
        )
        self._make_line(order, product, 4)
        self.assertEqual(get_availability(product, DAY, self.tenant), 6)


class GetBulkAvailabilityTests(_OrderHelperMixin, MadeFlowTestCase):
    def test_mix_with_and_without_capacity(self) -> None:
        p_limited = Product.objects.create(name="Croissant", tenant=self.tenant, daily_capacity=10)
        p_unlimited = Product.objects.create(name="Brood", tenant=self.tenant)
        order = self._make_order(self.tenant, self.customer)
        self._make_line(order, p_limited, 3)

        result = get_bulk_availability([p_limited.pk, p_unlimited.pk], DAY, self.tenant)
        self.assertIsNotNone(result[p_limited.pk])
        self.assertEqual(result[p_limited.pk].available, 7)  # type: ignore[union-attr]
        self.assertIsNone(result[p_unlimited.pk])

    def test_early_return_no_capacities(self) -> None:
        p1 = Product.objects.create(name="A", tenant=self.tenant)
        p2 = Product.objects.create(name="B", tenant=self.tenant)
        with self.assertNumQueries(3):
            # 1 query producten + 1 vaste bereik-probe + 1 vaste override-probe
            # (een product kan alleen een PeriodCapacityLimit of een
            # DailyCapacityOverride hebben); daarna early-return, geen tellingen.
            result = get_bulk_availability([p1.pk, p2.pk], DAY, self.tenant)
        self.assertIsNone(result[p1.pk])
        self.assertIsNone(result[p2.pk])


class BulkOverrideOnlyTests(_OrderHelperMixin, MadeFlowTestCase):
    """Bulk-pad: een DailyCapacityOverride telt ook ZONDER vaste limiet als cap.

    Regressie (een klantbakkerij): product zonder dag/week/periode-limiet met alleen
    een matrix-override kreeg ``None`` ("geen limiet") uit de bulk, terwijl de
    checkout (check_and_reserve) de override wel handhaafde.
    """

    def test_override_only_yields_capacity(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=12, tenant=self.tenant
        )
        order = self._make_order(self.tenant, self.customer)
        self._make_line(order, product, 3)

        result = get_bulk_availability([product.pk], DAY, self.tenant)
        info = result[product.pk]
        assert info is not None
        self.assertEqual(info.capacity, 12)
        self.assertEqual(info.available, 9)

    def test_override_zero_is_sold_out(self) -> None:
        """Nul is een aantal: cap 0 = uitverkocht, niet 'geen limiet'."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=0, tenant=self.tenant
        )
        result = get_bulk_availability([product.pk], DAY, self.tenant)
        info = result[product.pk]
        assert info is not None
        self.assertEqual(info.available, 0)
        self.assertTrue(info.is_sold_out)

    def test_override_beats_daily_capacity(self) -> None:
        """Bestaand gedrag geborgd: override wint van de vaste daglimiet."""
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=20)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=5, tenant=self.tenant
        )
        result = get_bulk_availability([product.pk], DAY, self.tenant)
        info = result[product.pk]
        assert info is not None
        self.assertEqual(info.capacity, 5)

    def test_no_limits_no_override_still_none(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        result = get_bulk_availability([product.pk], DAY, self.tenant)
        self.assertIsNone(result[product.pk])

    def test_override_other_date_does_not_count(self) -> None:
        """Een override op een andere datum dan pickup_date telt niet mee."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY + timedelta(days=1), capacity=4, tenant=self.tenant
        )
        result = get_bulk_availability([product.pk], DAY, self.tenant)
        self.assertIsNone(result[product.pk])

    def test_override_only_variant_resolves_via_root(self) -> None:
        """Variant zonder eigen cap erft de override van de capacity_root."""
        parent = Product.objects.create(name="Desem", tenant=self.tenant)
        variant = Product.objects.create(name="Desem groot", tenant=self.tenant, parent=parent)
        DailyCapacityOverride.objects.create(
            product=parent, date=DAY, capacity=6, tenant=self.tenant
        )
        result = get_bulk_availability([variant.pk], DAY, self.tenant)
        info = result[variant.pk]
        assert info is not None
        self.assertEqual(info.capacity, 6)


class BulkOverrideTenantIsolationTests(_OrderHelperMixin, TwoTenantTestCase):
    def test_other_tenant_override_does_not_leak(self) -> None:
        """Override van tenant B beinvloedt de beschikbaarheid van tenant A niet."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        other_product = Product.objects.create(name="Brood", tenant=self.other_tenant)
        DailyCapacityOverride.objects.create(
            product=other_product, date=DAY, capacity=2, tenant=self.other_tenant
        )
        result = get_bulk_availability([product.pk], DAY, self.tenant)
        self.assertIsNone(result[product.pk])


class CheckAndReserveTests(_OrderHelperMixin, MadeFlowTestCase):
    def test_sufficient_available(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        ok, available = check_and_reserve(product, DAY, self.tenant, 5)
        self.assertTrue(ok)
        self.assertEqual(available, 10)

    def test_insufficient_available(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        order = self._make_order(self.tenant, self.customer)
        self._make_line(order, product, 8)
        ok, available = check_and_reserve(product, DAY, self.tenant, 5)
        self.assertFalse(ok)
        self.assertEqual(available, 2)

    def test_no_capacity_skips_lock(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        ok, available = check_and_reserve(product, DAY, self.tenant, 100)
        self.assertTrue(ok)
        self.assertIsNone(available)


class TenantIsolationTests(_OrderHelperMixin, TwoTenantTestCase):
    def test_orders_from_other_tenant_not_counted(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        other_product = Product.objects.create(name="Brood", tenant=self.other_tenant)
        # Other tenant's order should not affect our availability
        other_order = self._make_order(self.other_tenant, self.other_customer)
        self._make_line(other_order, other_product, 8)

        self.assertEqual(get_availability(product, DAY, self.tenant), 10)

    def test_week_count_isolated_per_tenant(self) -> None:
        """Een week-bestelling van een andere tenant telt niet mee."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=40)
        other_product = Product.objects.create(
            name="Stol", tenant=self.other_tenant, weekly_capacity=40
        )
        other_order = self._make_order(self.other_tenant, self.other_customer, pickup_date=WEEK_MON)
        self._make_line(other_order, other_product, 30)

        self.assertEqual(get_availability(product, DAY, self.tenant), 40)


class WeekBoundsTests(MadeFlowTestCase):
    """week_bounds is een pure functie (ma, zo) rond een datum."""

    def test_midweek(self) -> None:
        self.assertEqual(week_bounds(DAY), (WEEK_MON, WEEK_SUN))

    def test_monday_is_own_start(self) -> None:
        self.assertEqual(week_bounds(WEEK_MON), (WEEK_MON, WEEK_SUN))

    def test_sunday_is_own_end(self) -> None:
        self.assertEqual(week_bounds(WEEK_SUN), (WEEK_MON, WEEK_SUN))


class RangeCountTests(_OrderHelperMixin, MadeFlowTestCase):
    """get_ordered_quantity_in_range telt over een datum-bereik."""

    def test_counts_orders_across_range(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        o1 = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        o2 = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(o1, product, 5)
        self._make_line(o2, product, 7)
        self.assertEqual(
            get_ordered_quantity_in_range(product, WEEK_MON, WEEK_SUN, self.tenant), 12
        )

    def test_excludes_orders_outside_range(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        inside = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        outside = self._make_order(self.tenant, self.customer, pickup_date=date(2026, 4, 20))
        self._make_line(inside, product, 5)
        self._make_line(outside, product, 9)
        self.assertEqual(get_ordered_quantity_in_range(product, WEEK_MON, WEEK_SUN, self.tenant), 5)


class WeeklyCapacityTests(_OrderHelperMixin, MadeFlowTestCase):
    """Week-laag: orders over ma-zo tellen samen tegen weekly_capacity."""

    def test_week_orders_sum_against_weekly_capacity(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=40)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        o_wed = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(o_mon, product, 25)
        self._make_line(o_wed, product, 10)
        # 40 - (25 + 10) = 5
        self.assertEqual(get_availability(product, DAY, self.tenant), 5)

    def test_week_only_no_day_cap(self) -> None:
        """Alleen een week-cap (geen dag-cap) levert toch een available op."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=40)
        order = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(order, product, 15)
        self.assertEqual(get_availability(product, DAY, self.tenant), 25)


class PeriodLimitTests(_OrderHelperMixin, MadeFlowTestCase):
    """Bereik-laag: orders binnen een PeriodCapacityLimit-venster tellen mee."""

    def test_range_orders_count_against_period_capacity(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=30,
            tenant=self.tenant,
        )
        o1 = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        o2 = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(o1, product, 8)
        self._make_line(o2, product, 12)
        # 30 - (8 + 12) = 10
        self.assertEqual(get_availability(product, DAY, self.tenant), 10)

    def test_non_covering_period_ignored(self) -> None:
        """Een bereik dat de pickup-datum niet dekt telt niet mee."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, daily_capacity=20)
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=date(2026, 5, 1),
            end_date=date(2026, 5, 7),
            capacity=1,
            tenant=self.tenant,
        )
        self.assertEqual(get_availability(product, DAY, self.tenant), 20)


class EffectiveMinimumTests(_OrderHelperMixin, MadeFlowTestCase):
    """Effectief available = minimum over alle lagen met een cap."""

    def _product_three_layers(self) -> Product:
        product = Product.objects.create(
            name="Stol", tenant=self.tenant, daily_capacity=20, weekly_capacity=50
        )
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=30,
            tenant=self.tenant,
        )
        return product

    def test_day_is_binding(self) -> None:
        """Dag 20, week 50, bereik 30; niets besteld -> dag (20) bindt."""
        product = self._product_three_layers()
        self.assertEqual(get_availability(product, DAY, self.tenant), 20)

    def test_period_is_binding(self) -> None:
        """Veel verspreid over de week -> bereik (30) wordt de strengste."""
        product = self._product_three_layers()
        # 25 op maandag (telt voor week+bereik, niet voor dag-woensdag)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 25)
        # dag: 20-0=20, week: 50-25=25, bereik: 30-25=5 -> min = 5
        self.assertEqual(get_availability(product, DAY, self.tenant), 5)

    def test_unlimited_layers_ignored(self) -> None:
        """Geen enkele cap -> None (onbeperkt)."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        self.assertIsNone(get_availability(product, DAY, self.tenant))

    def test_overlapping_ranges_strictest_wins(self) -> None:
        """Twee dekkende bereiken; de strengste (laagste available) wint."""
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=30,
            tenant=self.tenant,
        )
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=date(2026, 4, 1),
            end_date=date(2026, 4, 30),
            capacity=8,
            tenant=self.tenant,
        )
        self.assertEqual(get_availability(product, DAY, self.tenant), 8)


class BulkEffectiveMinimumTests(_OrderHelperMixin, MadeFlowTestCase):
    """get_bulk_availability geeft hetzelfde effectief-minimum als de single-API."""

    def test_bulk_min_over_layers(self) -> None:
        product = Product.objects.create(
            name="Stol", tenant=self.tenant, daily_capacity=20, weekly_capacity=50
        )
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=30,
            tenant=self.tenant,
        )
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 25)

        result = get_bulk_availability([product.pk], DAY, self.tenant)
        info = result[product.pk]
        assert info is not None
        self.assertEqual(info.available, 5)  # bereik bindt
        self.assertEqual(info.capacity, 30)
        self.assertEqual(info.ordered, 25)

    def test_bulk_variant_aggregation_week(self) -> None:
        """Week-cap geldt op capacity_root; varianten tellen samen."""
        parent = Product.objects.create(name="Desem", tenant=self.tenant, weekly_capacity=10)
        va = Product.objects.create(name="Desem A", tenant=self.tenant, parent=parent)
        vb = Product.objects.create(name="Desem B", tenant=self.tenant, parent=parent)
        o1 = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        o2 = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(o1, va, 4)
        self._make_line(o2, vb, 3)
        result = get_bulk_availability([parent.pk], DAY, self.tenant)
        info = result[parent.pk]
        assert info is not None
        self.assertEqual(info.available, 3)  # 10 - (4 + 3)


class BulkQueryBudgetTests(_OrderHelperMixin, MadeFlowTestCase):
    """Het query-budget van de bulk schaalt NIET met het aantal producten."""

    def _capped_product(self, name: str) -> Product:
        product = Product.objects.create(
            name=name, tenant=self.tenant, daily_capacity=20, weekly_capacity=50
        )
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=30,
            tenant=self.tenant,
        )
        return product

    def test_query_count_constant_in_n(self) -> None:
        """Vast budget: O(1), niet O(N).

        9 queries: producten, dekkende bereiken, varianten-batch, dag-overrides,
        dag-telling, override-datums (carve-out), 1 venster-telling, en sinds
        okt 2026 per telling (dag, venster) een voor de extra uit de matrix
        (``Tenant.extra_telt_in_limiet``). Geen per-product query.

        Let op de samenstelling: het bereik loopt hier van maandag tot zondag en
        valt dus samen met het week-venster, dus die twee tellingen zijn er één.
        Vóór de carve-out (jul 2026) waren het twee losse vensters zonder
        override-datum-lookup; het totaal bleef daardoor toevallig 7.
        """
        p1 = self._capped_product("A")
        p2 = self._capped_product("B")
        with self.assertNumQueries(9):
            get_bulk_availability([p1.pk, p2.pk], DAY, self.tenant)

        p3 = self._capped_product("C")
        p4 = self._capped_product("D")
        with self.assertNumQueries(9):
            get_bulk_availability([p1.pk, p2.pk, p3.pk, p4.pk], DAY, self.tenant)

    def test_query_count_constant_in_n_with_overrides(self) -> None:
        """Ook mét dag-instellingen blijft het budget vast.

        11 queries: de negen hierboven plus één telling per (root, datum) voor de
        override-dagen die weggestreept moeten worden, en de extra op die dagen.
        Die twee dekken ALLE roots en ALLE override-datums samen, dus ze schalen
        niet met N.
        """
        products = [self._capped_product(name) for name in ("A", "B")]
        for product in products:
            DailyCapacityOverride.objects.create(
                product=product, date=WEEK_MON, capacity=5, tenant=self.tenant
            )
        pks = [p.pk for p in products]
        with self.assertNumQueries(11):
            get_bulk_availability(pks, DAY, self.tenant)

        more = [self._capped_product(name) for name in ("C", "D")]
        for product in more:
            DailyCapacityOverride.objects.create(
                product=product, date=WEEK_MON, capacity=5, tenant=self.tenant
            )
        with self.assertNumQueries(11):
            get_bulk_availability(pks + [p.pk for p in more], DAY, self.tenant)


class CheckAndReserveLayersTests(_OrderHelperMixin, MadeFlowTestCase):
    """check_and_reserve weegt dag, week en bereik (effectief-minimum).

    NB: de test-DB is sqlite, waar ``select_for_update`` een no-op is; een echte
    multithread-race draait op Postgres (make check). De GATE-logica (effectief
    available vs gevraagd) wordt hier sequentieel getest, conform het patroon in
    api/tests/test_webshop_order_create_capaciteit.py.
    """

    def test_week_limit_blocks_overflow(self) -> None:
        """Week 10, maandag 8 besteld -> woensdag nog 2; 5 gevraagd faalt."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=10)
        order = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(order, product, 8)
        ok, available = check_and_reserve(product, DAY, self.tenant, 5)
        self.assertFalse(ok)
        self.assertEqual(available, 2)

    def test_week_limit_allows_within(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=10)
        order = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(order, product, 8)
        ok, available = check_and_reserve(product, DAY, self.tenant, 2)
        self.assertTrue(ok)
        self.assertEqual(available, 2)

    def test_range_limit_blocks_overflow(self) -> None:
        """Bereik 10 over de week, 9 besteld -> nog 1; 3 gevraagd faalt."""
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=10,
            tenant=self.tenant,
        )
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(order, product, 9)
        ok, available = check_and_reserve(product, DAY, self.tenant, 3)
        self.assertFalse(ok)
        self.assertEqual(available, 1)

    def test_effective_minimum_is_strictest(self) -> None:
        """Dag 20, week 50, bereik 30; 25 op maandag -> bereik bindt (5)."""
        product = Product.objects.create(
            name="Stol", tenant=self.tenant, daily_capacity=20, weekly_capacity=50
        )
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=30,
            tenant=self.tenant,
        )
        order = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(order, product, 25)
        ok, available = check_and_reserve(product, DAY, self.tenant, 6)
        self.assertFalse(ok)
        self.assertEqual(available, 5)

    def test_day_limit_regression_unchanged(self) -> None:
        """Alleen een dag-cap: gedrag identiek aan vóór de lock-rework."""
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(order, product, 8)
        ok, available = check_and_reserve(product, DAY, self.tenant, 5)
        self.assertFalse(ok)
        self.assertEqual(available, 2)

    def test_no_cap_fast_path_no_lock(self) -> None:
        """Geen enkele cap -> (True, None), geen lock/transactie."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        ok, available = check_and_reserve(product, DAY, self.tenant, 100)
        self.assertTrue(ok)
        self.assertIsNone(available)


class CheckAndReserveTenantTests(_OrderHelperMixin, TwoTenantTestCase):
    """Week-/bereik-reservering telt geen cross-tenant orders mee."""

    def test_week_reserve_ignores_other_tenant(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=10)
        other_product = Product.objects.create(
            name="Stol", tenant=self.other_tenant, weekly_capacity=10
        )
        other_order = self._make_order(self.other_tenant, self.other_customer, pickup_date=WEEK_MON)
        self._make_line(other_order, other_product, 9)
        ok, available = check_and_reserve(product, DAY, self.tenant, 10)
        self.assertTrue(ok)
        self.assertEqual(available, 10)


class BindingKindTests(_OrderHelperMixin, MadeFlowTestCase):
    """AvailabilityInfo.binding_kind benoemt de bindende laag (day/week/period)."""

    def test_day_binding_kind(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        info = get_bulk_availability([product.pk], DAY, self.tenant)[product.pk]
        assert info is not None
        self.assertEqual(info.binding_kind, "day")

    def test_day_override_beats_week_bulk_and_single_agree(self) -> None:
        """Dag-instelling 15 bij weekplan 11: beide paden zeggen 'day' (voorrangsregel)."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=15, tenant=self.tenant
        )
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 7)
        bulk_info = get_bulk_availability([product.pk], DAY, self.tenant)[product.pk]
        assert bulk_info is not None
        self.assertEqual(bulk_info.binding_kind, "day")
        self.assertEqual(bulk_info.available, 15)
        self.assertEqual(get_availability(product, DAY, self.tenant), 15)

    def test_week_binding_kind_without_override(self) -> None:
        """Zonder dag-instelling bindt de weekcap gewoon (de planning geldt dan)."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 7)
        bulk_info = get_bulk_availability([product.pk], DAY, self.tenant)[product.pk]
        assert bulk_info is not None
        self.assertEqual(bulk_info.binding_kind, "week")
        self.assertEqual(bulk_info.available, 4)
        self.assertEqual(get_availability(product, DAY, self.tenant), 4)

    def test_period_binding_kind(self) -> None:
        product = Product.objects.create(
            name="Stol", tenant=self.tenant, daily_capacity=20, weekly_capacity=50
        )
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=30,
            tenant=self.tenant,
        )
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 25)
        info = get_bulk_availability([product.pk], DAY, self.tenant)[product.pk]
        assert info is not None
        self.assertEqual(info.binding_kind, "period")

    def test_single_day_period_stays_period(self) -> None:
        """Een periode van precies één dag heet 'period', niet 'day'."""
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=DAY,
            end_date=DAY,
            capacity=5,
            tenant=self.tenant,
        )
        info = get_bulk_availability([product.pk], DAY, self.tenant)[product.pk]
        assert info is not None
        self.assertEqual(info.binding_kind, "period")


class DeliveryOrdersCountTests(_OrderHelperMixin, MadeFlowTestCase):
    """Bezorg-orders (delivery_date gevuld, pickup_date None) tellen mee in de cap."""

    def test_delivery_order_counts_in_day_availability(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        order = self._make_delivery_order(self.tenant, self.customer, delivery_date=DAY)
        self._make_line(order, product, 7)
        self.assertEqual(get_availability(product, DAY, self.tenant), 3)

    def test_delivery_order_counts_in_range(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        order = self._make_delivery_order(self.tenant, self.customer, delivery_date=WEEK_MON)
        self._make_line(order, product, 4)
        self.assertEqual(get_ordered_quantity_in_range(product, WEEK_MON, WEEK_SUN, self.tenant), 4)

    def test_mixed_pickup_and_delivery_sum(self) -> None:
        """Afhaal 6 + bezorg 3 op dezelfde dag met cap 10 -> nog 1."""
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        pickup = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(pickup, product, 6)
        delivery = self._make_delivery_order(self.tenant, self.customer, delivery_date=DAY)
        self._make_line(delivery, product, 3)
        self.assertEqual(get_availability(product, DAY, self.tenant), 1)

    def test_delivery_order_counts_in_bulk(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        order = self._make_delivery_order(self.tenant, self.customer, delivery_date=DAY)
        self._make_line(order, product, 8)
        info = get_bulk_availability([product.pk], DAY, self.tenant)[product.pk]
        assert info is not None
        self.assertEqual(info.available, 2)

    def test_delivery_order_blocks_check_and_reserve(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        order = self._make_delivery_order(self.tenant, self.customer, delivery_date=DAY)
        self._make_line(order, product, 9)
        ok, available = check_and_reserve(product, DAY, self.tenant, 2)
        self.assertFalse(ok)
        self.assertEqual(available, 1)

    def test_cancelled_delivery_order_does_not_count(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        order = self._make_delivery_order(
            self.tenant, self.customer, delivery_date=DAY, status="cancelled"
        )
        self._make_line(order, product, 9)
        self.assertEqual(get_availability(product, DAY, self.tenant), 10)


class CheckAndReservePoolTests(_OrderHelperMixin, MadeFlowTestCase):
    """De reservering kent de gedeelde pot: snelpad en grendel.

    Pot van 10 kg met twee broden van elk 1000 gram deeg, en een weekschema
    waarin woensdag voor woensdag bakt (``DAY``). Geen van beide producten heeft
    een eigen dag- of weekplafond; hun enige plafond komt uit de pot.

    NB: de test-DB is sqlite, waar ``select_for_update`` een no-op is. De GATE
    (komen twee bestellingen samen over de kilo's heen) wordt hier sequentieel
    getest, conform ``CheckAndReserveLayersTests``; dat de grendel op de POT-rij
    valt en niet op de productrij, staat vast in
    ``test_de_grendel_valt_op_de_pot_en_niet_op_het_product``. Een echte
    multithread-race draait op Postgres (make check).
    """

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        schema: dict[str, object] = {
            str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
        }
        schema["3"] = {"bakes": True, "kilos": "10.000", "serves": [3]}
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=schema
        )
        self.brood = self._lid("Desembrood")
        self.pistolet = self._lid("Pistolet")

    def _lid(self, naam: str) -> Product:
        """Lid met een handmatig deeggewicht van 1000 gram; geen eigen plafond."""
        product = Product.objects.create(name=naam, tenant=self.tenant)
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        return product

    def test_pool_lid_zonder_eigen_plafond_glipt_niet_langs_het_snelpad(self) -> None:
        """De pot is het plafond: 10 kg deelt door 1000 gram is 10 stuks."""
        ok, available = check_and_reserve(self.brood, DAY, self.tenant, 100)
        self.assertFalse(ok)
        self.assertEqual(available, 10)

    def test_twee_producten_uit_dezelfde_pot_komen_niet_over_de_kilos(self) -> None:
        """9 broden verkocht laat 1 kg over; 5 pistolets past daar niet in."""
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(order, self.brood, 9)
        ok, available = check_and_reserve(self.pistolet, DAY, self.tenant, 5)
        self.assertFalse(ok)
        self.assertEqual(available, 1)

    def test_binnen_de_kilos_mag_het_gewoon(self) -> None:
        """Dezelfde pot, maar wel passend: geen fout-positieve blokkade."""
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(order, self.brood, 9)
        ok, available = check_and_reserve(self.pistolet, DAY, self.tenant, 1)
        self.assertTrue(ok)
        self.assertEqual(available, 1)

    def test_de_grendel_valt_op_de_pot_en_niet_op_het_product(self) -> None:
        """Alle leden van een pot moeten op dezelfde rij wachten.

        Locken op de productrij zou twee klanten met verschillende broden uit
        dezelfde pot langs elkaar laten glippen: ze wachten dan niet op elkaar en
        lezen allebei dezelfde vrije ruimte.
        """
        pool_id = active_pool_id_for(self.pistolet, self.tenant)
        self.assertEqual(pool_id, self.pool.pk)
        with transaction.atomic():
            gegrendeld = _lock_capacity_row(self.pistolet, pool_id)
        self.assertIsInstance(gegrendeld, DoughPool)
        self.assertEqual(gegrendeld.pk, self.pool.pk)

    def test_zonder_pot_valt_de_grendel_op_de_capacity_root(self) -> None:
        """Regressie: een gewoon product wordt nog steeds op zijn eigen rij gegrendeld."""
        los = Product.objects.create(name="Taart", tenant=self.tenant, daily_capacity=5)
        self.assertIsNone(active_pool_id_for(los, self.tenant))
        with transaction.atomic():
            gegrendeld = _lock_capacity_row(los, None)
        self.assertIsInstance(gegrendeld, Product)
        self.assertEqual(gegrendeld.pk, los.pk)

    def test_vlag_uit_laat_de_pot_buiten_beschouwing(self) -> None:
        """Regressie: zonder de vlag gedraagt alles zich als voor deze feature."""
        self.tenant.dough_pool_enabled = False
        self.tenant.save(update_fields=["dough_pool_enabled"])
        ok, available = check_and_reserve(self.brood, DAY, self.tenant, 100)
        self.assertTrue(ok)
        self.assertIsNone(available)

    def test_pot_op_inactief_laat_de_pot_buiten_beschouwing(self) -> None:
        """Een uitgezette pot is geen plafond van nul; het lidmaatschap blijft staan."""
        self.pool.is_active = False
        self.pool.save(update_fields=["is_active"])
        ok, available = check_and_reserve(self.brood, DAY, self.tenant, 100)
        self.assertTrue(ok)
        self.assertIsNone(available)
