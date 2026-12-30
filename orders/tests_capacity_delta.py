"""Tests voor `orders/services/capacity.py::validate_capacity_delta` (COMMIT_10).

Aparte file (niet in `tests_order_edit.py`) omdat dat file dicht tegen de
400-regel architecture-budget zit.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.capacity import validate_capacity_delta
from orders.services.capacity_error import CapacityError
from products.models import DailyCapacityOverride, Product, ProductPrice


class CapacityDeltaTests(MadeFlowTestCase):
    """`validate_capacity_delta` voorkomt dubbeltelling van eigen order-bijdrage."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.tomorrow = timezone.localdate() + timedelta(days=1)
        self.day_after = timezone.localdate() + timedelta(days=2)

        # Cap-rooted product: daily_capacity 20
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=20,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )

        # Eigen order: 5 broden op tomorrow
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=self.tomorrow,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("17.50"),
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=5,
            unit_price=Decimal("3.50"),
            total_price=Decimal("17.50"),
            total_tax=Decimal("1.58"),
            tax_rate=Decimal("0.0900"),
        )

    def _make_other_order(self, qty: int, pickup_date: date | None = None) -> None:
        """Maak een andere order van een nieuwe customer met `qty` broden op pickup_date."""
        from customers.models import Customer

        other = Customer.objects.create(
            tenant=self.tenant,
            name=f"Other {qty}",
            email=f"other{qty}@example.com",
            price_category=self.price_category,
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=other,
            pickup_date=pickup_date or self.tomorrow,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal(str(qty * 3.5)),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=qty,
            unit_price=Decimal("3.50"),
            total_price=Decimal(str(qty * 3.5)),
            total_tax=Decimal("0.32"),
            tax_rate=Decimal("0.0900"),
        )

    def test_capacity_delta_allows_no_op_change(self) -> None:
        """5 broden naar 5 broden: faalt niet (eigen contributie afgetrokken)."""
        self._make_other_order(qty=10)  # totaal andere=10 + eigen=5 = 15, cap=20
        validate_capacity_delta(self.order, [(self.product.id, 5)])  # geen exception

    def test_capacity_delta_allows_increase_within_remaining(self) -> None:
        """5 naar 7, andere orders=10, cap=20: ok (15 < 20 → 17 < 20)."""
        self._make_other_order(qty=10)
        validate_capacity_delta(self.order, [(self.product.id, 7)])

    def test_capacity_delta_blocks_increase_over_cap(self) -> None:
        """5 naar 25, cap=20: faalt."""
        with self.assertRaises(ValueError) as ctx:
            validate_capacity_delta(self.order, [(self.product.id, 25)])
        self.assertIn("Brood", str(ctx.exception))

    def test_capacity_error_str_matches_legacy_message(self) -> None:
        """Regressie: str() identiek aan de oude kale ValueError-melding."""
        with self.assertRaises(CapacityError) as ctx:
            validate_capacity_delta(self.order, [(self.product.id, 25)])
        self.assertEqual(
            str(ctx.exception),
            "Wijziging niet mogelijk: Brood - nog 20 beschikbaar (gevraagd: 25).",
        )
        self.assertIsInstance(ctx.exception, ValueError)
        problem = ctx.exception.problems[0]
        self.assertEqual(problem.product_id, self.product.pk)
        self.assertEqual(problem.requested, 25)
        self.assertEqual(problem.available, 20)
        self.assertEqual(problem.fulfilment_date, self.tomorrow)

    def test_capacity_error_zero_keeps_legacy_fragment(self) -> None:
        """Bij 0 blijft het edit-pad 'nog 0 beschikbaar' zeggen (geen uitverkocht)."""
        self._make_other_order(qty=20)  # cap vol zonder eigen bijdrage
        with self.assertRaises(CapacityError) as ctx:
            validate_capacity_delta(self.order, [(self.product.id, 6)])
        self.assertEqual(
            str(ctx.exception),
            "Wijziging niet mogelijk: Brood - nog 0 beschikbaar (gevraagd: 6).",
        )

    def test_capacity_delta_allows_decrease(self) -> None:
        """5 naar 3 (verlaging): altijd ok, ook bij andere orders die cap volmaken."""
        self._make_other_order(qty=15)  # 15 + 5 = 20 (cap), maar wij verlagen
        validate_capacity_delta(self.order, [(self.product.id, 3)])  # 15 + 3 = 18 <= 20

    def test_capacity_delta_on_variant_uses_parent_root(self) -> None:
        """Variant-product gebruikt parent's capacity_root voor de cap-check."""
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Brood variant",
            variant_name="Half",
            sku="BR001-H",
            is_active=True,
            vat_category=self.vat_laag,
            parent=self.product,  # parent heeft cap=20
        )
        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("2.00")
        )
        # Vraag 17 variants - samen met eigen 5 = 22 > 20, want zelfde root
        with self.assertRaises(ValueError):
            validate_capacity_delta(self.order, [(self.product.id, 5), (variant.id, 17)])

    def test_capacity_delta_on_date_shift(self) -> None:
        """Datum-shift: cap-check op nieuwe datum, eigen contributie op nieuwe datum=0."""
        # Andere orders op day_after = 18 broden, cap=20, ruimte=2
        self._make_other_order(qty=18, pickup_date=self.day_after)

        # Wijziging: zelfde 5 broden, datum-shift naar day_after.
        # Op day_after: 18 (others) + 5 (eigen verschoven) = 23 > 20 → faalt
        with self.assertRaises(ValueError):
            validate_capacity_delta(
                self.order, [(self.product.id, 5)], new_pickup_date=self.day_after
            )

        # Vergelijking: op tomorrow met dezelfde 5 (geen datum-shift) zou het OK zijn
        validate_capacity_delta(self.order, [(self.product.id, 5)])  # geen exception


# Vaste dates binnen één kalenderweek (ma 2026-04-13 .. zo 2026-04-19); week-grens
# is datum-onafhankelijk in validate_capacity_delta (geen cutoff-check daar).
# De klasses hieronder bevriezen "nu" op 2026-04-08 (wo, week ervoor) zodat deze
# datums permanent in de TOEKOMST liggen: de vandaag-of-eerder-carve-out zou de
# cap-check anders overslaan zodra de echte klok voorbij april 2026 is.
WEEK_MON = date(2026, 4, 13)
WEEK_TUE = date(2026, 4, 14)
WEEK_WED = date(2026, 4, 15)
WEEK_THU = date(2026, 4, 16)
WEEK_FRI = date(2026, 4, 17)
NEXT_WEEK_MON = date(2026, 4, 20)


class WeekRangeCapacityDeltaTests(FrozenTimeMixin, MadeFlowTestCase):
    """Edit-delta weegt week/bereik mee, met correcte per-laag eigen-bijdrage."""

    FIXED_NOW = datetime(2026, 4, 8, 12, 0, 0)  # woensdag vóór WEEK_MON

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Stol",
            sku="ST001",
            is_active=True,
            vat_category=self.vat_laag,
            weekly_capacity=10,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.00")
        )

    def _order(self, qty: int, pickup_date: date, *, own: bool = False):  # type: ignore[no-untyped-def]
        from customers.models import Customer

        customer = self.customer
        if not own:
            customer = Customer.objects.create(
                tenant=self.tenant,
                name=f"Other {qty}-{pickup_date}",
                email=f"o{qty}{pickup_date}@example.com",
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
            total_tax=Decimal("0.45") * qty,
            tax_rate=Decimal("0.0900"),
        )
        return order

    def test_week_limit_blocks_increase(self) -> None:
        """Week 10, andere order 3 op maandag, eigen 5 op woensdag -> 8 vragen faalt."""
        self._order(3, WEEK_MON)
        own = self._order(5, WEEK_WED, own=True)
        with self.assertRaises(ValueError):
            validate_capacity_delta(own, [(self.product.id, 8)])

    def test_week_noop_allowed_with_own_excluded(self) -> None:
        """5->5: eigen bijdrage wordt afgetrokken, geen valse weigering."""
        self._order(3, WEEK_MON)
        own = self._order(5, WEEK_WED, own=True)
        validate_capacity_delta(own, [(self.product.id, 5)])  # 3 + 5 = 8 <= 10

    def test_same_week_shift_does_not_double_count_own(self) -> None:
        """Eigen order van maandag naar woensdag (zelfde week): eigen bijdrage telt
        niet dubbel, dus de verschuiving is toegestaan (3 ander + 5 eigen = 8 <= 10)."""
        self._order(3, WEEK_TUE)
        own = self._order(5, WEEK_MON, own=True)
        validate_capacity_delta(own, [(self.product.id, 5)], new_pickup_date=WEEK_WED)

    def test_cross_week_shift_uses_target_week(self) -> None:
        """Shift naar volgende week waar al 8 staat: eigen bijdrage telt daar nog
        niet mee, 5 erbij = 13 > 10 -> faalt."""
        self._order(8, NEXT_WEEK_MON)
        own = self._order(5, WEEK_MON, own=True)
        with self.assertRaises(ValueError):
            validate_capacity_delta(own, [(self.product.id, 5)], new_pickup_date=NEXT_WEEK_MON)

    def test_period_limit_blocks_increase(self) -> None:
        """Eenmalig bereik 6 over de week bindt strenger dan de week-cap 10."""
        from products.models import PeriodCapacityLimit

        PeriodCapacityLimit.objects.create(
            product=self.product,
            start_date=WEEK_MON,
            end_date=date(2026, 4, 19),
            capacity=6,
            tenant=self.tenant,
        )
        self._order(2, WEEK_MON)
        own = self._order(3, WEEK_WED, own=True)
        # bereik: 2 + 3 = 5 besteld, nog 1; 3 vragen (5->3 zou ok, maar 5 vragen faalt)
        with self.assertRaises(ValueError):
            validate_capacity_delta(own, [(self.product.id, 5)])

    # -- Verschuiven van/naar een override-dag (carve-out + eigen-bijdrage) --
    # De verraderlijkste combinatie: een order die van een override-dag af naar
    # een andere dag in dezelfde week schuift. De eigen bijdrage is al uit de
    # weektelling gecarved; hem via exclude_qty nog eens aftrekken liet het
    # edit-pad over het weekplan heen (fail-open, koude blik 24 jul).

    def test_shift_off_override_day_that_overbooks_is_blocked(self) -> None:
        """Week 10, donderdag override 30 met eigen 8, vrijdag 5 van anderen.

        De eigen 8 naar vrijdag schuiven zou de niet-override-dagen op 13 brengen
        (> 10). Mag niet: de eigen bijdrage is al gecarved, dus niet dubbel eruit.
        """
        DailyCapacityOverride.objects.create(
            product=self.product, date=WEEK_THU, capacity=30, tenant=self.tenant
        )
        self._order(5, WEEK_FRI)
        own = self._order(8, WEEK_THU, own=True)

        with self.assertRaises(CapacityError):
            validate_capacity_delta(own, [(self.product.id, 8)], new_pickup_date=WEEK_FRI)

    def test_shift_off_override_day_within_the_week_is_allowed(self) -> None:
        """Zelfde opzet maar eigen 3: 5 + 3 = 8 <= 10, dus toegestaan."""
        DailyCapacityOverride.objects.create(
            product=self.product, date=WEEK_THU, capacity=30, tenant=self.tenant
        )
        self._order(5, WEEK_FRI)
        own = self._order(3, WEEK_THU, own=True)

        validate_capacity_delta(own, [(self.product.id, 3)], new_pickup_date=WEEK_FRI)

    def test_shift_onto_override_day_uses_the_day_setting(self) -> None:
        """Naar een override-dag toe: de dag-instelling wint, week telt daar niet.

        Eigen 6 op vrijdag, donderdag override 30. Verplaatst naar donderdag mag
        de order tot 30 groeien (30 ok, 31 faalt), ongehinderd door het weekplan.
        """
        DailyCapacityOverride.objects.create(
            product=self.product, date=WEEK_THU, capacity=30, tenant=self.tenant
        )
        own = self._order(6, WEEK_FRI, own=True)

        validate_capacity_delta(own, [(self.product.id, 30)], new_pickup_date=WEEK_THU)
        with self.assertRaises(CapacityError):
            validate_capacity_delta(own, [(self.product.id, 31)], new_pickup_date=WEEK_THU)

    def test_same_week_shift_between_normal_days_still_subtracts_own(self) -> None:
        """Regressie: zonder override werkt de eigen-bijdrage-aftrek als vanouds.

        Anderen 3 op dinsdag, eigen 5 op maandag, geen override. Naar woensdag
        schuiven mag (3 ander + 5 eigen = 8 <= 10); de fix raakt dit geval niet.
        """
        self._order(3, WEEK_TUE)
        own = self._order(5, WEEK_MON, own=True)

        validate_capacity_delta(own, [(self.product.id, 5)], new_pickup_date=WEEK_WED)


class DeliveryCapacityDeltaTests(FrozenTimeMixin, MadeFlowTestCase):
    """Bezorg-orders krijgen op het edit-pad dezelfde cap-check als afhaal.

    Regressie: vóór de fulfilment-datum-fix returnde validate_capacity_delta
    meteen bij pickup_date=None, dus een bezorg-order-edit kende geen cap.
    """

    FIXED_NOW = datetime(2026, 4, 8, 12, 0, 0)  # woensdag vóór self.day

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR002",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=10,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.day = date(2026, 4, 15)

    def _delivery_order(self, qty: int, *, own: bool = False) -> Order:
        from customers.models import Customer

        customer = self.customer
        if not own:
            customer = Customer.objects.create(
                tenant=self.tenant,
                name=f"Other {qty}",
                email=f"od{qty}@example.com",
                price_category=self.price_category,
            )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            pickup_date=None,
            delivery_date=self.day,
            fulfilment_type="delivery",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=qty,
            unit_price=Decimal("3.50"),
            total_price=Decimal("3.50") * qty,
            total_tax=Decimal("0.32") * qty,
            tax_rate=Decimal("0.0900"),
        )
        return order

    def test_delivery_edit_blocks_increase_over_cap(self) -> None:
        """Cap 10, andere bezorg-order 6, eigen 3 -> naar 6 vragen faalt (6+6>10)."""
        self._delivery_order(6)
        own = self._delivery_order(3, own=True)
        with self.assertRaises(ValueError):
            validate_capacity_delta(own, [(self.product.id, 6)])

    def test_delivery_edit_noop_allowed_with_own_excluded(self) -> None:
        """3->3: eigen bijdrage afgetrokken op delivery_date, geen valse weigering."""
        self._delivery_order(6)
        own = self._delivery_order(3, own=True)
        validate_capacity_delta(own, [(self.product.id, 3)])  # 6 + 3 = 9 <= 10

    def test_delivery_edit_allows_increase_within_remaining(self) -> None:
        self._delivery_order(5)
        own = self._delivery_order(3, own=True)
        validate_capacity_delta(own, [(self.product.id, 5)])  # 5 + 5 = 10 <= 10


class TodayCarveOutCapacityDeltaTests(FrozenTimeMixin, MadeFlowTestCase):
    """Edit-pad slaat de cap over vanaf vandaag terug (productie is geweest).

    De cap is een productie-planningslimiet, geen verkooplimiet: een al gebakken
    brood over de toonbank verlaagt de bakcapaciteit niet. De carve-out is
    datum-gebaseerd (niet aanroeper-gebaseerd), zodat een toekomstige order die
    via de kassa langskomt geen cap-lek wordt.
    """

    FIXED_NOW = datetime(2026, 5, 6, 12, 0, 0)  # woensdag (FrozenTimeMixin-default)

    def setUp(self) -> None:
        super().setUp()
        self.today = self.FIXED_NOW.date()
        self.yesterday = self.today - timedelta(days=1)
        self.tomorrow = self.today + timedelta(days=1)
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DES001",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=10,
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
                name=f"Other {qty}-{pickup_date}",
                email=f"c{qty}{pickup_date}@example.com",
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
            total_tax=Decimal("0.45") * qty,
            tax_rate=Decimal("0.0900"),
        )
        return order

    def test_edit_of_today_order_above_cap_is_allowed(self) -> None:
        """Kassa-scenario: dagcap vol, los brood erbij op een vandaag-order mag."""
        self._order(10, self.today)  # cap van 10 al helemaal vol
        own = self._order(2, self.today, own=True)

        validate_capacity_delta(own, [(self.product.id, 3)])  # geen CapacityError

    def test_today_is_included_in_the_carve_out(self) -> None:
        """Grens: `<= vandaag`, dus vandaag zelf slaat de cap al over."""
        own = self._order(2, self.today, own=True)

        validate_capacity_delta(own, [(self.product.id, 999)])

    def test_edit_of_past_order_above_cap_is_allowed(self) -> None:
        """Gisteren ligt nog verder achter de productie; zelfde carve-out."""
        own = self._order(2, self.yesterday, own=True)

        validate_capacity_delta(own, [(self.product.id, 999)])

    def test_edit_of_future_order_above_cap_still_blocks(self) -> None:
        """Geen lek: morgen is nog te bakken, dus de cap bindt gewoon."""
        self._order(8, self.tomorrow)
        own = self._order(2, self.tomorrow, own=True)

        with self.assertRaises(CapacityError):
            validate_capacity_delta(own, [(self.product.id, 5)])  # 8 + 5 = 13 > 10

    def test_shift_to_a_future_date_still_blocks(self) -> None:
        """Datum-shift van vandaag naar morgen wordt op de NIEUWE datum getoetst."""
        self._order(8, self.tomorrow)
        own = self._order(2, self.today, own=True)

        with self.assertRaises(CapacityError):
            validate_capacity_delta(own, [(self.product.id, 5)], new_pickup_date=self.tomorrow)

    def test_create_path_still_blocks_an_order_for_today(self) -> None:
        """Tripwire: de carve-out mag NIET naar het create-pad lekken.

        Een nieuwe order is ook vandaag een nieuwe productieclaim; alleen de
        expliciete backoffice-override (COMMIT_2) doorbreekt die muur.
        """
        from orders.services.order_create import OrderLineInput, create_order

        self._order(10, self.today)  # cap vol

        with self.assertRaises(CapacityError):
            create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=self.product.pk, quantity=1)],
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=self.today,
                pickup_location=self.location,
                tenant=self.tenant,
            )
