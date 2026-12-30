"""Elk consumerend pad bewijst de nieuwe dagregel op EEN gedeeld scenario.

De voorrangsregel (dag-instelling wint van week/periode) leeft in de motor en
propageert vanzelf naar webshop, checkout en order-wijzigen omdat alles door
dezelfde functies loopt. Deze tests bewijzen dat het getal daar ook echt
verandert, en dat de paden onderling hetzelfde getal geven, zodat de webshop
nooit meer belooft dan de checkout toelaat.

Gedeeld scenario: product met weekplan 11, 7 besteld eerder in de week (maandag),
donderdag een dag-instelling van 30. Verwacht op donderdag: 30 beschikbaar (min
wat er die dag al besteld is), niet 4. Zonder de dag-instelling geldt de planning
gewoon (tegenproef).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.capacity import validate_capacity_delta
from orders.services.capacity_error import CapacityError
from orders.services.order_create import OrderLineInput, create_order
from products.models import Product, ProductPrice
from products.services.availability import (
    check_and_reserve,
    get_availability,
    get_bulk_availability,
)

WEEK_MON = date(2026, 4, 13)  # maandag
DONDERDAG = date(2026, 4, 16)  # zelfde week, de override-dag
WEEK_SUN = date(2026, 4, 19)


class _Scenario(FrozenTimeMixin, MadeFlowTestCase):
    """Bouwt het gedeelde scenario op: weekplan 11, 7 op maandag, donderdag knop 30.

    "Nu" staat vast op woensdag 2026-04-08, de week vóór het scenario, zodat
    WEEK_MON/DONDERDAG permanent in de toekomst liggen. Zonder die bevriezing
    zou de vandaag-of-eerder-carve-out in het edit-pad de cap-check overslaan
    zodra de echte klok voorbij april 2026 is.
    """

    FIXED_NOW = datetime(2026, 4, 8, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Stol",
            sku="ST-DAGREGEL",
            is_active=True,
            vat_category=self.vat_laag,
            weekly_capacity=11,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.00")
        )

    def _order(self, qty: int, pickup_date: date, *, own: bool = False) -> Order:
        from customers.models import Customer

        customer = self.customer
        if not own:
            customer = Customer.objects.create(
                tenant=self.tenant,
                name=f"Ander {qty}-{pickup_date}",
                email=f"a{qty}{pickup_date}@example.com",
                price_category=self.price_category,
            )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            pickup_date=pickup_date,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
            tax_rate=Decimal("0.0900"),
            total_tax=Decimal("0.45") * qty,
        )
        return order

    def _set_day(self, capacity: int) -> None:
        from products.models import DailyCapacityOverride

        DailyCapacityOverride.objects.update_or_create(
            product=self.product,
            date=DONDERDAG,
            tenant=self.tenant,
            defaults={"capacity": capacity},
        )

    def _checkout(self, qty: int, pickup_date: date = DONDERDAG) -> Order:
        return create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.pk, quantity=qty)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=pickup_date,
            pickup_location=self.location,
            tenant=self.tenant,
        )[0]


class WebshopEnBadgePadTests(_Scenario):
    """Webshop-lijst (bulk) en restant-badge (single) volgen de dag-instelling."""

    def test_bulk_and_single_show_thirty_on_the_override_day(self) -> None:
        self._order(7, WEEK_MON)
        self._set_day(30)

        single = get_availability(self.product, DONDERDAG, self.tenant)
        bulk = get_bulk_availability([self.product.pk], DONDERDAG, self.tenant)[self.product.pk]

        self.assertEqual(single, 30)
        assert bulk is not None
        self.assertEqual(bulk.available, 30)
        self.assertEqual(bulk.binding_kind, "day")

    def test_without_override_the_planning_still_holds(self) -> None:
        """Tegenproef: geen dag-instelling -> donderdag volgt gewoon het weekplan (4)."""
        self._order(7, WEEK_MON)

        single = get_availability(self.product, DONDERDAG, self.tenant)
        bulk = get_bulk_availability([self.product.pk], DONDERDAG, self.tenant)[self.product.pk]

        self.assertEqual(single, 4)
        assert bulk is not None
        self.assertEqual(bulk.available, 4)


class CheckoutPadTests(_Scenario):
    """create_order laat op de override-dag toe wat de dag-instelling zegt."""

    def test_checkout_allows_up_to_the_day_setting(self) -> None:
        self._order(7, WEEK_MON)
        self._set_day(30)

        # 30 mag (webshop belooft 30), 31 niet.
        order = self._checkout(30)
        self.assertIsNotNone(order)

    def test_checkout_blocks_one_above_the_day_setting(self) -> None:
        self._order(7, WEEK_MON)
        self._set_day(30)

        with self.assertRaises(CapacityError) as ctx:
            self._checkout(31)
        # Vorm van de melding blijft identiek (str = de oude legacy-tekst).
        self.assertIn("beschikbaar", str(ctx.exception))
        self.assertIn("gevraagd", str(ctx.exception))

    def test_order_rejected_under_old_rule_now_goes_through(self) -> None:
        """Onder de oude min-regel had de week (nog 4) 12 geweigerd; nu mag het."""
        self._order(7, WEEK_MON)
        self._set_day(30)

        order = self._checkout(12)
        self.assertIsNotNone(order)

    def test_without_override_the_week_still_blocks(self) -> None:
        """Tegenproef: zonder dag-instelling weigert de week 5 op donderdag (nog 4)."""
        self._order(7, WEEK_MON)

        with self.assertRaises(CapacityError):
            self._checkout(5)

    def test_webshop_promise_matches_checkout_headroom(self) -> None:
        """De webshop mag nooit meer beloven dan de checkout toelaat."""
        self._order(7, WEEK_MON)
        self._set_day(30)

        beloofd = get_availability(self.product, DONDERDAG, self.tenant)
        assert beloofd is not None
        # Precies het beloofde aantal past; eentje meer niet.
        ok, available = check_and_reserve(self.product, DONDERDAG, self.tenant, beloofd)
        self.assertTrue(ok)
        self.assertEqual(available, beloofd)
        self.assertFalse(check_and_reserve(self.product, DONDERDAG, self.tenant, beloofd + 1)[0])


class OrderWijzigenPadTests(_Scenario):
    """validate_capacity_delta volgt de dag-instelling en trekt de eigen order af."""

    def test_edit_up_to_the_day_setting_is_allowed(self) -> None:
        self._order(7, WEEK_MON)
        self._set_day(30)
        own = self._order(10, DONDERDAG, own=True)

        # Eigen 10 wordt afgetrokken: 30 - 0 anderen = 30 ruimte, 30 vragen mag.
        validate_capacity_delta(own, [(self.product.id, 30)])

    def test_edit_one_above_the_day_setting_fails(self) -> None:
        self._order(7, WEEK_MON)
        self._set_day(30)
        own = self._order(10, DONDERDAG, own=True)

        with self.assertRaises(CapacityError):
            validate_capacity_delta(own, [(self.product.id, 31)])

    def test_own_contribution_excluded_on_the_override_day(self) -> None:
        """De verraderlijke combinatie: carve-out plus eigen-bijdrage-exclusie.

        Anderen 5 op donderdag, eigen 10 op donderdag, dag-instelling 30. De eigen
        10 telt eenmalig niet mee, dus er is 30 - 5 = 25 ruimte; 20 vragen mag,
        26 niet.
        """
        self._order(7, WEEK_MON)
        self._set_day(30)
        self._order(5, DONDERDAG)
        own = self._order(10, DONDERDAG, own=True)

        validate_capacity_delta(own, [(self.product.id, 20)])
        with self.assertRaises(CapacityError):
            validate_capacity_delta(own, [(self.product.id, 26)])

    def test_without_override_the_week_still_binds_the_edit(self) -> None:
        """Tegenproef: zonder dag-instelling weegt de week het edit-pad (nog 4)."""
        self._order(7, WEEK_MON)
        own = self._order(3, DONDERDAG, own=True)

        # Eigen 3 eruit: week 11 - 7 = 4 ruimte, 4 mag, 5 niet.
        validate_capacity_delta(own, [(self.product.id, 4)])
        with self.assertRaises(CapacityError):
            validate_capacity_delta(own, [(self.product.id, 5)])


class PadenGevenHetzelfdeGetalTests(_Scenario):
    """Webshop, checkout en order-wijzigen geven bewijsbaar hetzelfde getal."""

    def test_all_paths_agree_on_the_override_day(self) -> None:
        self._order(7, WEEK_MON)
        self._set_day(30)

        webshop = get_availability(self.product, DONDERDAG, self.tenant)
        bulk = get_bulk_availability([self.product.pk], DONDERDAG, self.tenant)[self.product.pk]
        _ok, reserve_available = check_and_reserve(self.product, DONDERDAG, self.tenant, 1)

        assert bulk is not None
        self.assertEqual(webshop, 30)
        self.assertEqual(bulk.available, 30)
        self.assertEqual(reserve_available, 30)

        # Order-wijzigen: een verse eigen order van 0 zou tot 30 mogen groeien.
        own = self._order(0, DONDERDAG, own=True)
        validate_capacity_delta(own, [(self.product.id, 30)])
        with self.assertRaises(CapacityError):
            validate_capacity_delta(own, [(self.product.id, 31)])


class OverrideDagCarveOutAndereDagenTests(_Scenario):
    """De override-dag maakt op de andere dagen ruimte vrij (carve-out), overal gelijk."""

    def test_lowering_the_day_frees_room_on_the_rest_of_the_week(self) -> None:
        """Donderdag op 3 gezet: die 3 tellen niet mee in de week, dus vrijdag houdt 4."""
        vrijdag = DONDERDAG + timedelta(days=1)
        self._order(7, WEEK_MON)
        self._set_day(3)
        self._order(3, DONDERDAG)

        self.assertEqual(get_availability(self.product, vrijdag, self.tenant), 4)
        # Checkout op vrijdag mag 4, niet 5.
        self.assertIsNotNone(self._checkout(4, pickup_date=vrijdag))
        with self.assertRaises(CapacityError):
            self._checkout(1, pickup_date=vrijdag)
