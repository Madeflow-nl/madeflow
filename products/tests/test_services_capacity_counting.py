"""Tests voor de tel-primitieven in products/services/capacity_counting.py.

Deze module beantwoordt alleen "hoeveel is er besteld in dit venster"; de
voorrangsregel en de snapshots zitten in availability.py en worden elders getest.
Deelt de order-helpers en de vaste datums met test_services_availability.py.
"""

from __future__ import annotations

from datetime import timedelta

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import DailyCapacityOverride, Product
from products.services.capacity_counting import (
    aggregate_ordered_per_root,
    aggregate_ordered_per_root_per_date,
    carve_override_days,
    countable_product_ids,
    get_ordered_quantity,
    get_ordered_quantity_in_range,
    ordered_excluding_override_days,
    ordered_split_on_override_days,
    override_dates_in_range,
    override_dates_per_root,
)
from products.tests.test_services_availability import (
    DAY,
    WEEK_MON,
    WEEK_SUN,
    _OrderHelperMixin,
)


class CountableProductIdsTests(MadeFlowTestCase):
    """countable_product_ids: de root plus zijn levende varianten."""

    def test_root_without_variants_is_just_itself(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        self.assertEqual(countable_product_ids(product), [product.pk])

    def test_variants_are_included(self) -> None:
        parent = Product.objects.create(name="Desem", tenant=self.tenant)
        variant = Product.objects.create(name="Desem groot", tenant=self.tenant, parent=parent)
        self.assertEqual(sorted(countable_product_ids(parent)), sorted([parent.pk, variant.pk]))

    def test_archived_variants_are_left_out(self) -> None:
        """Een gearchiveerde variant drukt niet meer op de cap van de root."""
        parent = Product.objects.create(name="Desem", tenant=self.tenant)
        Product.objects.create(
            name="Desem oud", tenant=self.tenant, parent=parent, is_archived=True
        )
        self.assertEqual(countable_product_ids(parent), [parent.pk])


class OrderedQuantityTests(_OrderHelperMixin, MadeFlowTestCase):
    """get_ordered_quantity(_in_range): tellen op fulfilment-datum."""

    def test_counts_pickup_and_delivery_on_their_own_date(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        afhaal = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(afhaal, product, 4)
        bezorg = self._make_delivery_order(self.tenant, self.customer, delivery_date=DAY)
        self._make_line(bezorg, product, 3)

        self.assertEqual(get_ordered_quantity(product, DAY, self.tenant), 7)

    def test_range_spans_the_whole_window(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 5)
        o_day = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(o_day, product, 2)

        self.assertEqual(get_ordered_quantity_in_range(product, WEEK_MON, WEEK_SUN, self.tenant), 7)
        self.assertEqual(get_ordered_quantity_in_range(product, DAY, DAY, self.tenant), 2)

    def test_cancelled_orders_do_not_count(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY, status="cancelled")
        self._make_line(order, product, 9)

        self.assertEqual(get_ordered_quantity(product, DAY, self.tenant), 0)

    def test_variant_lines_count_on_the_root(self) -> None:
        parent = Product.objects.create(name="Desem", tenant=self.tenant)
        variant = Product.objects.create(name="Desem groot", tenant=self.tenant, parent=parent)
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(order, variant, 6)

        self.assertEqual(get_ordered_quantity(parent, DAY, self.tenant), 6)


class AggregateOrderedPerRootTests(_OrderHelperMixin, MadeFlowTestCase):
    """aggregate_ordered_per_root: dezelfde telling, maar per root in 1 query."""

    def test_totals_land_on_the_capacity_root(self) -> None:
        parent = Product.objects.create(name="Desem", tenant=self.tenant)
        variant = Product.objects.create(name="Desem groot", tenant=self.tenant, parent=parent)
        los = Product.objects.create(name="Brood", tenant=self.tenant)
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(order, variant, 4)
        self._make_line(order, parent, 1)
        self._make_line(order, los, 2)

        result = aggregate_ordered_per_root(
            [parent.pk, variant.pk, los.pk],
            DAY,
            DAY,
            self.tenant,
            {parent.pk: parent.pk, variant.pk: parent.pk, los.pk: los.pk},
        )

        self.assertEqual(result[parent.pk], 5)
        self.assertEqual(result[los.pk], 2)

    def test_matches_the_single_product_count(self) -> None:
        """Bulk en single geven hetzelfde getal voor dezelfde input."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 5)
        bezorg = self._make_delivery_order(self.tenant, self.customer, delivery_date=DAY)
        self._make_line(bezorg, product, 3)

        bulk = aggregate_ordered_per_root(
            [product.pk], WEEK_MON, WEEK_SUN, self.tenant, {product.pk: product.pk}
        )
        self.assertEqual(
            bulk[product.pk],
            get_ordered_quantity_in_range(product, WEEK_MON, WEEK_SUN, self.tenant),
        )

    def test_products_without_orders_are_absent(self) -> None:
        """Geen regels = geen sleutel; de caller leest met .get(rpk, 0)."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        result = aggregate_ordered_per_root(
            [product.pk], DAY, DAY, self.tenant, {product.pk: product.pk}
        )
        self.assertEqual(result, {})


class CountingTenantIsolationTests(_OrderHelperMixin, TwoTenantTestCase):
    """Orders van een andere tenant tellen nooit mee."""

    def test_other_tenant_orders_are_not_counted(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        vreemd = self._make_order(self.other_tenant, self.other_customer, pickup_date=DAY)
        self._make_line(vreemd, product, 8)

        self.assertEqual(get_ordered_quantity(product, DAY, self.tenant), 0)
        self.assertEqual(
            aggregate_ordered_per_root(
                [product.pk], DAY, DAY, self.tenant, {product.pk: product.pk}
            ),
            {},
        )


class OverrideDatesTests(_OrderHelperMixin, MadeFlowTestCase):
    """De datums waarop een root een eigen dag-instelling heeft."""

    def test_only_dates_inside_the_window(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        binnen = WEEK_MON + timedelta(days=3)
        buiten = WEEK_MON + timedelta(days=10)
        for day in (binnen, buiten):
            DailyCapacityOverride.objects.create(
                product=product, date=day, capacity=5, tenant=self.tenant
            )

        self.assertEqual(
            override_dates_in_range(product, WEEK_MON, WEEK_SUN, self.tenant), [binnen]
        )

    def test_per_root_groups_by_product(self) -> None:
        a = Product.objects.create(name="A", tenant=self.tenant)
        b = Product.objects.create(name="B", tenant=self.tenant)
        thursday = WEEK_MON + timedelta(days=3)
        DailyCapacityOverride.objects.create(
            product=a, date=thursday, capacity=5, tenant=self.tenant
        )
        DailyCapacityOverride.objects.create(
            product=a, date=WEEK_MON, capacity=6, tenant=self.tenant
        )
        DailyCapacityOverride.objects.create(
            product=b, date=thursday, capacity=7, tenant=self.tenant
        )

        result = override_dates_per_root([a.pk, b.pk], WEEK_MON, WEEK_SUN, self.tenant)

        self.assertEqual(sorted(result[a.pk]), sorted([WEEK_MON, thursday]))
        self.assertEqual(result[b.pk], [thursday])


class OrderedExcludingOverrideDaysTests(_OrderHelperMixin, MadeFlowTestCase):
    """De telling die een week- of periodelaag hoort te begrenzen."""

    def test_without_overrides_it_equals_the_plain_count(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        order = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(order, product, 7)

        self.assertEqual(
            ordered_excluding_override_days(product, WEEK_MON, WEEK_SUN, self.tenant),
            get_ordered_quantity_in_range(product, WEEK_MON, WEEK_SUN, self.tenant),
        )

    def test_orders_on_an_override_day_are_subtracted(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        thursday = WEEK_MON + timedelta(days=3)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, product, 30)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 7)

        self.assertEqual(
            ordered_excluding_override_days(product, WEEK_MON, WEEK_SUN, self.tenant), 7
        )

    def test_delivery_orders_are_subtracted_too(self) -> None:
        """Bezorg-orders tellen op delivery_date; de aftrek moet dat spiegelen."""
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        thursday = WEEK_MON + timedelta(days=3)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        bezorg = self._make_delivery_order(self.tenant, self.customer, delivery_date=thursday)
        self._make_line(bezorg, product, 12)

        self.assertEqual(
            ordered_excluding_override_days(product, WEEK_MON, WEEK_SUN, self.tenant), 0
        )

    def test_override_day_without_orders_subtracts_nothing(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        thursday = WEEK_MON + timedelta(days=3)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 7)

        self.assertEqual(
            ordered_excluding_override_days(product, WEEK_MON, WEEK_SUN, self.tenant), 7
        )


class AggregateOrderedPerRootPerDateTests(_OrderHelperMixin, MadeFlowTestCase):
    """De aftrek-kant van de carve-out in het bulk-pad."""

    def test_totals_are_split_per_date(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        thursday = WEEK_MON + timedelta(days=3)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 5)
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, product, 8)

        result = aggregate_ordered_per_root_per_date(
            [product.pk], [WEEK_MON, thursday], self.tenant, {product.pk: product.pk}
        )

        self.assertEqual(result[(product.pk, WEEK_MON)], 5)
        self.assertEqual(result[(product.pk, thursday)], 8)

    def test_delivery_date_is_the_fulfilment_date(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        bezorg = self._make_delivery_order(self.tenant, self.customer, delivery_date=DAY)
        self._make_line(bezorg, product, 4)

        result = aggregate_ordered_per_root_per_date(
            [product.pk], [DAY], self.tenant, {product.pk: product.pk}
        )

        self.assertEqual(result[(product.pk, DAY)], 4)

    def test_no_dates_means_no_query_and_no_rows(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        with self.assertNumQueries(0):
            result = aggregate_ordered_per_root_per_date(
                [product.pk], [], self.tenant, {product.pk: product.pk}
            )
        self.assertEqual(result, {})


class CarveOverrideDaysTests(MadeFlowTestCase):
    """carve_override_days is puur rekenwerk op al opgehaalde data."""

    def test_subtracts_only_the_dates_of_that_root(self) -> None:
        thursday = WEEK_MON + timedelta(days=3)
        carved = carve_override_days(
            {1: 30, 2: 12},
            WEEK_MON,
            WEEK_SUN,
            {1: [thursday]},
            {(1, thursday): 20, (2, thursday): 9},
        )
        # Root 2 heeft geen override-datum, dus zijn telling blijft heel.
        self.assertEqual(carved, {1: 10, 2: 12})

    def test_dates_outside_the_window_are_ignored(self) -> None:
        buiten = WEEK_MON + timedelta(days=10)
        carved = carve_override_days({1: 30}, WEEK_MON, WEEK_SUN, {1: [buiten]}, {(1, buiten): 20})
        self.assertEqual(carved, {1: 30})

    def test_never_goes_negative(self) -> None:
        carved = carve_override_days(
            {1: 5}, WEEK_MON, WEEK_SUN, {1: [WEEK_MON]}, {(1, WEEK_MON): 99}
        )
        self.assertEqual(carved, {1: 0})

    def test_empty_input_is_empty_output(self) -> None:
        self.assertEqual(carve_override_days({}, WEEK_MON, WEEK_SUN, {}, {}), {})


class OrderedSplitOnOverrideDaysTests(_OrderHelperMixin, MadeFlowTestCase):
    """De twee getallen in een keer: wat begrenst en wat er werkelijk staat."""

    def test_both_counts_in_one_call(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        thursday = WEEK_MON + timedelta(days=3)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, product, 30)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 7)

        limiting, total = ordered_split_on_override_days(product, WEEK_MON, WEEK_SUN, self.tenant)

        self.assertEqual(limiting, 7)
        self.assertEqual(total, 37)

    def test_without_overrides_both_are_equal(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        order = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(order, product, 7)

        limiting, total = ordered_split_on_override_days(product, WEEK_MON, WEEK_SUN, self.tenant)

        self.assertEqual((limiting, total), (7, 7))

    def test_the_limiting_half_matches_the_older_helper(self) -> None:
        """Waarheids-contract: ordered_excluding_override_days is deze eerste helft."""
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        thursday = WEEK_MON + timedelta(days=3)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, product, 12)

        limiting, _total = ordered_split_on_override_days(product, WEEK_MON, WEEK_SUN, self.tenant)
        self.assertEqual(
            limiting, ordered_excluding_override_days(product, WEEK_MON, WEEK_SUN, self.tenant)
        )


class SplitParentTests(_OrderHelperMixin, MadeFlowTestCase):
    """Een gesplitste bestelling telt een keer: de kinderen, nooit de parent.

    De parent houdt zijn status en zijn regels als audit-spoor, de kinderen zijn
    de echte bestellingen (docs/reference/ORDER_SPLIT_INVARIANTS.md).
    """

    def _gesplitst(self, product: Product, aantal: int) -> None:
        parent = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        parent.is_split_parent = True
        parent.save(update_fields=["is_split_parent"])
        self._make_line(parent, product, aantal)
        kind = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        kind.split_parent = parent
        kind.save(update_fields=["split_parent"])
        self._make_line(kind, product, aantal)

    def test_split_parent_telt_niet_mee_alleen_zijn_kinderen(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        self._gesplitst(product, 3)

        self.assertEqual(get_ordered_quantity(product, DAY, self.tenant), 3)
        self.assertEqual(get_ordered_quantity_in_range(product, WEEK_MON, WEEK_SUN, self.tenant), 3)

    def test_ook_de_bulk_tellingen_slaan_de_parent_over(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        self._gesplitst(product, 3)
        roots = {product.pk: product.pk}

        self.assertEqual(
            aggregate_ordered_per_root([product.pk], WEEK_MON, WEEK_SUN, self.tenant, roots),
            {product.pk: 3},
        )
        self.assertEqual(
            aggregate_ordered_per_root_per_date([product.pk], [DAY], self.tenant, roots),
            {(product.pk, DAY): 3},
        )


class SplitParentTenantIsolationTests(_OrderHelperMixin, TwoTenantTestCase):
    """De split-filter versoepelt de tenant-scoping niet."""

    def test_split_kind_van_een_andere_tenant_telt_niet_mee(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        parent = self._make_order(self.other_tenant, self.other_customer, pickup_date=DAY)
        parent.is_split_parent = True
        parent.save(update_fields=["is_split_parent"])
        kind = self._make_order(self.other_tenant, self.other_customer, pickup_date=DAY)
        kind.split_parent = parent
        kind.save(update_fields=["split_parent"])
        self._make_line(kind, product, 8)

        self.assertEqual(get_ordered_quantity(product, DAY, self.tenant), 0)
