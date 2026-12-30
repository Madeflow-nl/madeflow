"""Tests for server-side capacity validation in checkout."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from orders.services.capacity_error import CapacityError
from orders.services.order_create import OrderLineInput, create_order
from products.models import PeriodCapacityLimit, Product, ProductPrice

DAY = date(2026, 4, 15)  # woensdag; week = ma 2026-04-13 .. zo 2026-04-19
WEEK_MON = date(2026, 4, 13)
WEEK_SUN = date(2026, 4, 19)


class _OrderMixin:
    """Shared helpers for capacity checkout tests."""

    def _setup_product(self, tenant: Tenant, daily_capacity: int | None = None) -> Product:
        product = Product.objects.create(
            tenant=tenant,
            name="Desembrood",
            is_active=True,
            daily_capacity=daily_capacity,
            vat_category=self.vat_laag,  # type: ignore[attr-defined]
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,  # type: ignore[attr-defined]
            price=Decimal("5.00"),
            is_available=True,
        )
        return product

    def _setup_location(self, tenant: Tenant) -> PickupLocation:
        return PickupLocation.objects.create(
            tenant=tenant, name="Winkel", type="shop", is_active=True
        )

    def _make_order(self, tenant: Tenant, customer: Customer, product: Product, qty: int) -> Order:
        order = Order.objects.create(
            tenant=tenant,
            customer=customer,
            pickup_date=DAY,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("0.45") * qty,
        )
        return order


class CapacityCheckoutTests(_OrderMixin, MadeFlowTestCase):
    """Tests for capacity validation in create_order."""

    def setUp(self) -> None:
        super().setUp()
        self.location = self._setup_location(self.tenant)

    def test_order_within_capacity(self) -> None:
        product = self._setup_product(self.tenant, daily_capacity=10)
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=product.pk, quantity=5)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=DAY,
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertIsNotNone(order)

    def test_order_exceeds_capacity(self) -> None:
        product = self._setup_product(self.tenant, daily_capacity=10)
        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=product.pk, quantity=15)],
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=DAY,
                pickup_location=self.location,
                tenant=self.tenant,
            )
        self.assertIn("Desembrood", str(ctx.exception))

    def test_capacity_error_str_matches_legacy_message(self) -> None:
        """Regressie: str(CapacityError) == de oude kale ValueError-melding.

        Elk bestaand except ValueError-pad (webshop, kassa, recurring) toont
        dus exact dezelfde tekst als voor de structurering.
        """
        product = self._setup_product(self.tenant, daily_capacity=10)
        self._make_order(self.tenant, self.customer, product, 6)
        with self.assertRaises(CapacityError) as ctx:
            create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=product.pk, quantity=6)],
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=DAY,
                pickup_location=self.location,
                tenant=self.tenant,
            )
        self.assertEqual(
            str(ctx.exception),
            "Bestelling niet mogelijk: Desembrood - nog 4 beschikbaar (gevraagd: 6).",
        )
        self.assertIsInstance(ctx.exception, ValueError)
        problem = ctx.exception.problems[0]
        self.assertEqual(problem.product_id, product.pk)
        self.assertEqual(problem.requested, 6)
        self.assertEqual(problem.available, 4)
        self.assertEqual(problem.fulfilment_date, DAY)

    def test_capacity_error_str_sold_out_fragment(self) -> None:
        """Uitverkocht-variant behoudt het bestaande meldings-fragment."""
        product = self._setup_product(self.tenant, daily_capacity=5)
        self._make_order(self.tenant, self.customer, product, 5)
        with self.assertRaises(CapacityError) as ctx:
            create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=product.pk, quantity=1)],
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=DAY,
                pickup_location=self.location,
                tenant=self.tenant,
            )
        self.assertEqual(str(ctx.exception), "Bestelling niet mogelijk: Desembrood - uitverkocht.")

    def test_multiple_products_all_problems_reported(self) -> None:
        p1 = self._setup_product(self.tenant, daily_capacity=5)
        p1.name = "Product A"
        p1.save(update_fields=["name"])
        p2 = Product.objects.create(
            tenant=self.tenant,
            name="Product B",
            is_active=True,
            daily_capacity=3,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=p2, category=self.price_category, price=Decimal("4.00"), is_available=True
        )
        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=[
                    OrderLineInput(product_id=p1.pk, quantity=10),
                    OrderLineInput(product_id=p2.pk, quantity=10),
                ],
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=DAY,
                pickup_location=self.location,
                tenant=self.tenant,
            )
        msg = str(ctx.exception)
        self.assertIn("Product A", msg)
        self.assertIn("Product B", msg)

    def test_no_capacity_no_extra_queries(self) -> None:
        product = self._setup_product(self.tenant, daily_capacity=None)
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=product.pk, quantity=100)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=DAY,
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertIsNotNone(order)

    def test_counter_skips_capacity_check(self) -> None:
        product = self._setup_product(self.tenant, daily_capacity=1)
        # Fill capacity
        self._make_order(self.tenant, self.customer, product, 1)
        # Counter order should still succeed
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=product.pk, quantity=5)],
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )
        self.assertIsNotNone(order)

    def test_skip_capacity_check_flag(self) -> None:
        product = self._setup_product(self.tenant, daily_capacity=1)
        self._make_order(self.tenant, self.customer, product, 1)
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=product.pk, quantity=5)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=DAY,
            pickup_location=self.location,
            tenant=self.tenant,
            skip_capacity_check=True,
        )
        self.assertIsNotNone(order)

    def test_variant_aggregates_on_parent(self) -> None:
        parent = self._setup_product(self.tenant, daily_capacity=5)
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood groot",
            parent=parent,
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("7.00"), is_available=True
        )
        # Existing order on parent fills 3 of 5
        self._make_order(self.tenant, self.customer, parent, 3)
        # Ordering 3 more via variant should fail (3+3 > 5)
        with self.assertRaises(ValueError):
            create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=variant.pk, quantity=3)],
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=DAY,
                pickup_location=self.location,
                tenant=self.tenant,
            )

    def test_pending_orders_count(self) -> None:
        product = self._setup_product(self.tenant, daily_capacity=5)
        # Pending order fills 4
        order = self._make_order(self.tenant, self.customer, product, 4)
        order.status = "pending"
        order.save(update_fields=["status"])
        # Ordering 2 more should fail (4+2 > 5)
        with self.assertRaises(ValueError):
            create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=product.pk, quantity=2)],
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=DAY,
                pickup_location=self.location,
                tenant=self.tenant,
            )


class WeekAndRangeCapacityCheckoutTests(_OrderMixin, MadeFlowTestCase):
    """create_order leunt op het effectief-minimum (dag/week/bereik) via check_and_reserve."""

    def setUp(self) -> None:
        super().setUp()
        self.location = self._setup_location(self.tenant)

    def _make_order_on(self, product: Product, qty: int, pickup_date: date) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=pickup_date,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("0.45") * qty,
        )
        return order

    def _checkout(self, product: Product, qty: int, **kwargs: object) -> tuple[Order, str]:
        defaults: dict[str, object] = {
            "customer": self.customer,
            "lines": [OrderLineInput(product_id=product.pk, quantity=qty)],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": DAY,
            "pickup_location": self.location,
            "tenant": self.tenant,
        }
        defaults.update(kwargs)
        return create_order(**defaults)  # type: ignore[arg-type]

    def test_week_limit_blocks_checkout(self) -> None:
        """Week 10, maandag 8 besteld -> woensdag 5 bestellen faalt."""
        product = Product.objects.create(
            tenant=self.tenant,
            name="Stol",
            is_active=True,
            vat_category=self.vat_laag,
            weekly_capacity=10,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("5.00"), is_available=True
        )
        self._make_order_on(product, 8, WEEK_MON)
        with self.assertRaises(ValueError) as ctx:
            self._checkout(product, 5)
        self.assertIn("Stol", str(ctx.exception))

    def test_range_limit_blocks_checkout(self) -> None:
        """Eenmalig bereik 10 over de week, 9 besteld -> 3 bestellen faalt."""
        product = Product.objects.create(
            tenant=self.tenant, name="Stol", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("5.00"), is_available=True
        )
        PeriodCapacityLimit.objects.create(
            product=product, start_date=WEEK_MON, end_date=WEEK_SUN, capacity=10, tenant=self.tenant
        )
        self._make_order_on(product, 9, DAY)
        with self.assertRaises(ValueError):
            self._checkout(product, 3)

    def test_week_limit_allows_within(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="Stol",
            is_active=True,
            vat_category=self.vat_laag,
            weekly_capacity=10,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("5.00"), is_available=True
        )
        self._make_order_on(product, 8, WEEK_MON)
        order, _token = self._checkout(product, 2)
        self.assertIsNotNone(order)

    def test_recurring_gate_blocks_week_overflow(self) -> None:
        """Regressie: herhaalbestellingen lopen via create_order(skip_capacity_check=False)
        (recurring_orders/services/generate.py:146). Dezelfde poort vangt de
        week-limiet af; er is geen aparte recurring-blokkering nodig.
        """
        product = Product.objects.create(
            tenant=self.tenant,
            name="Stol",
            is_active=True,
            vat_category=self.vat_laag,
            weekly_capacity=10,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("5.00"), is_available=True
        )
        self._make_order_on(product, 8, WEEK_MON)
        with self.assertRaises(ValueError):
            self._checkout(product, 5, skip_capacity_check=False)


class DeliveryCapacityCheckoutTests(_OrderMixin, MadeFlowTestCase):
    """Bezorg-orders gaan door dezelfde cap- en beschikbaarheidschecks als afhaal.

    Regressie: vóór de fulfilment-datum-fix hingen alle checks aan pickup_date
    (None bij bezorging), waardoor bezorg-orders de cap volledig omzeilden.
    """

    def setUp(self) -> None:
        super().setUp()
        shipping = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=shipping,
            category=self.price_category,
            price=Decimal("4.95"),
            is_available=True,
        )

    def _delivery_checkout(self, product: Product, qty: int, **kwargs: object) -> tuple[Order, str]:
        defaults: dict[str, object] = {
            "customer": self.customer,
            "lines": [OrderLineInput(product_id=product.pk, quantity=qty)],
            "fulfilment_type": "delivery",
            "payment_method": "cod",
            "delivery_date": DAY,
            "shipping_address": {"shipping_address_1": "Bakkerstraat 1", "shipping_city": "Ede"},
            "tenant": self.tenant,
        }
        defaults.update(kwargs)
        return create_order(**defaults)  # type: ignore[arg-type]

    def _make_delivery_order(self, product: Product, qty: int, delivery_date: date = DAY) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=None,
            delivery_date=delivery_date,
            fulfilment_type="delivery",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("0.45") * qty,
        )
        return order

    def test_delivery_order_exceeding_capacity_blocked(self) -> None:
        product = self._setup_product(self.tenant, daily_capacity=10)
        with self.assertRaises(ValueError) as ctx:
            self._delivery_checkout(product, 15)
        self.assertIn("Desembrood", str(ctx.exception))

    def test_delivery_order_within_capacity(self) -> None:
        product = self._setup_product(self.tenant, daily_capacity=10)
        order, _token = self._delivery_checkout(product, 5)
        self.assertIsNotNone(order)

    def test_pickup_orders_count_against_delivery(self) -> None:
        """Cap is gedeeld: afhaal 8/10 gevuld -> bezorg-order van 3 faalt."""
        product = self._setup_product(self.tenant, daily_capacity=10)
        self._make_order(self.tenant, self.customer, product, 8)
        with self.assertRaises(ValueError):
            self._delivery_checkout(product, 3)

    def test_delivery_orders_count_against_pickup(self) -> None:
        """Cap is gedeeld: bezorg 8/10 gevuld -> afhaal-checkout van 3 faalt."""
        product = self._setup_product(self.tenant, daily_capacity=10)
        self._make_delivery_order(product, 8)
        location = self._setup_location(self.tenant)
        with self.assertRaises(ValueError):
            create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=product.pk, quantity=3)],
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=DAY,
                pickup_location=location,
                tenant=self.tenant,
            )

    def test_delivery_sequential_fill_blocks_overflow(self) -> None:
        """Twee bezorg-orders na elkaar: de tweede stuit op het restant."""
        product = self._setup_product(self.tenant, daily_capacity=10)
        self._delivery_checkout(product, 8)
        with self.assertRaises(ValueError):
            self._delivery_checkout(product, 3)

    def test_delivery_respects_available_days(self) -> None:
        """Product alleen op zaterdag beschikbaar -> bezorging op woensdag faalt."""
        product = self._setup_product(self.tenant, daily_capacity=None)
        product.available_days = [6]  # zaterdag; DAY is een woensdag
        product.save(update_fields=["available_days"])
        with self.assertRaises(ValueError) as ctx:
            self._delivery_checkout(product, 1)
        self.assertIn("Niet beschikbaar", str(ctx.exception))


class CapacityTenantIsolationTests(_OrderMixin, TwoTenantTestCase):
    """Tenant isolation: orders from other tenant don't affect capacity."""

    def setUp(self) -> None:
        super().setUp()
        self.location = self._setup_location(self.tenant)

    def test_other_tenant_orders_not_counted(self) -> None:
        product = self._setup_product(self.tenant, daily_capacity=5)
        # Other tenant fills their capacity
        other_product = Product.objects.create(
            tenant=self.other_tenant, name="Brood", daily_capacity=5, is_active=True
        )
        self._make_order(self.other_tenant, self.other_customer, other_product, 5)
        # Our tenant should still have full capacity
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=product.pk, quantity=5)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=DAY,
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertIsNotNone(order)
