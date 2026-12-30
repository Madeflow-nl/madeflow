"""Tests for OrderService.create_order()."""

from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from accounts.models import CustomerAccount
from core.constants import MAX_QUANTITY_PER_LINE
from core.models import Tenant
from customers.models import Address, Customer
from orders.models import Order, PickupLocation
from orders.services.order_create import (
    OrderLineInput,
    _calculate_line_prices,
    create_order,
)
from products.models import PriceCategory, Product, ProductOption, ProductPrice, VatCategory


class OrderServiceTestBase(TestCase):
    """Base test class with common setup."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

        # Customer
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )

        # VAT categories (from migrations)
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)  # 9%
        self.vat_hoog = VatCategory.objects.get(slug="hoog", tenant=self.tenant)  # 21%

        # Price categories
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )
        self.wholesale, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="wholesale",
            defaults={"name": "Wholesale", "display_incl_vat": False},
        )

        # Products
        self.product1 = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.product2 = Product.objects.create(
            tenant=self.tenant,
            name="Taart",
            sku="TRT001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIP001",
            is_active=True,
            vat_category=self.vat_hoog,
            is_shipping_fee=True,
        )

        # Prices (retail = incl VAT)
        ProductPrice.objects.create(
            product=self.product1, category=self.retail, price=Decimal("5.00")
        )
        ProductPrice.objects.create(
            product=self.product2, category=self.retail, price=Decimal("25.00")
        )
        ProductPrice.objects.create(
            product=self.shipping_product, category=self.retail, price=Decimal("6.95")
        )

        # Prices (wholesale = excl VAT)
        ProductPrice.objects.create(
            product=self.product1, category=self.wholesale, price=Decimal("4.00")
        )
        ProductPrice.objects.create(
            product=self.product2, category=self.wholesale, price=Decimal("20.00")
        )
        ProductPrice.objects.create(
            product=self.shipping_product, category=self.wholesale, price=Decimal("5.74")
        )

        # Pickup location
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

        # Shipping address
        self.shipping_address = {
            "billing_name": "Jan Jansen",
            "billing_email": "jan@example.com",
            "billing_phone": "0612345678",
            "billing_address_1": "Hoofdstraat 1",
            "billing_postcode": "1234AB",
            "billing_city": "Amsterdam",
            "billing_country": "NL",
            "shipping_name": "Jan Jansen",
            "shipping_address_1": "Hoofdstraat 1",
            "shipping_postcode": "1234AB",
            "shipping_city": "Amsterdam",
            "shipping_country": "NL",
        }


class QuantityCapTests(OrderServiceTestBase):
    """Fail-closed cap: create_order weigert quantity boven MAX_QUANTITY_PER_LINE.

    Dit is het vangnet voor callers die de checkout-serializer omzeilen
    (backoffice-kassa, management commands, shell).
    """

    def test_quantity_above_cap_raises_and_saves_nothing(self) -> None:
        """quantity boven de cap -> ValueError, geen Order opgeslagen."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=MAX_QUANTITY_PER_LINE + 1)]
        count_before = Order.objects.count()

        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=date(2026, 2, 15),
                pickup_location=self.location,
                tenant=self.tenant,
            )

        self.assertIn(str(MAX_QUANTITY_PER_LINE), str(ctx.exception))
        self.assertEqual(Order.objects.count(), count_before)


class AccountDiscountOrderTests(OrderServiceTestBase):
    """COMMIT_3: persoonlijke klantkorting bevriest in OrderLine.unit_price.

    Wholesale (display_incl_vat=False) zodat unit_price gelijk is aan de excl
    basisprijs en de gekorte bedragen exact te asserten zijn.
    """

    def _account(
        self,
        *,
        pct: Decimal,
        options: bool = False,
        shipping: bool = False,
    ) -> CustomerAccount:
        user = User.objects.create(username="disc-order@klant.nl", email="disc-order@klant.nl")
        return CustomerAccount.objects.create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            discount_percentage=pct,
            discount_includes_options=options,
            discount_includes_shipping=shipping,
        )

    def _pickup_order(
        self, account: CustomerAccount | None, option_ids: list[int] | None = None
    ) -> Order:
        lines = [
            OrderLineInput(
                product_id=self.product1.pk,
                quantity=1,
                selected_option_ids=option_ids or [],
            )
        ]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            price_category_slug="wholesale",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
            account=account,
        )
        return order

    def _delivery_order(self, account: CustomerAccount | None) -> Order:
        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product1.pk, quantity=1)],
            fulfilment_type="delivery",
            payment_method="cod",
            price_category_slug="wholesale",
            delivery_date=date(2026, 2, 15),
            shipping_address=self.shipping_address,
            tenant=self.tenant,
            account=account,
        )
        return order

    def test_base_price_discounted_into_unit_price(self) -> None:
        order = self._pickup_order(self._account(pct=Decimal("5")))
        # wholesale 4.00 - 5% = 3.80, bevroren in unit_price
        self.assertEqual(order.lines.get(product=self.product1).unit_price, Decimal("3.80"))

    def test_no_account_keeps_full_price(self) -> None:
        order = self._pickup_order(None)
        self.assertEqual(order.lines.get(product=self.product1).unit_price, Decimal("4.00"))

    def test_zero_percentage_keeps_full_price(self) -> None:
        order = self._pickup_order(self._account(pct=Decimal("0")))
        self.assertEqual(order.lines.get(product=self.product1).unit_price, Decimal("4.00"))

    def test_option_not_discounted_when_toggle_off(self) -> None:
        option = ProductOption.objects.create(
            product=self.product1,
            name="Gesneden",
            price_adjustment=Decimal("1.00"),
            is_active=True,
        )
        order = self._pickup_order(
            self._account(pct=Decimal("5"), options=False), option_ids=[option.pk]
        )
        # base 3.80 + optie 1.00 (niet gekort) = 4.80
        self.assertEqual(order.lines.get(product=self.product1).unit_price, Decimal("4.80"))

    def test_option_discounted_when_toggle_on(self) -> None:
        option = ProductOption.objects.create(
            product=self.product1,
            name="Gesneden",
            price_adjustment=Decimal("1.00"),
            is_active=True,
        )
        order = self._pickup_order(
            self._account(pct=Decimal("5"), options=True), option_ids=[option.pk]
        )
        # base 3.80 + optie 0.95 = 4.75
        self.assertEqual(order.lines.get(product=self.product1).unit_price, Decimal("4.75"))

    def test_shipping_not_discounted_when_toggle_off(self) -> None:
        order = self._delivery_order(self._account(pct=Decimal("5"), shipping=False))
        self.assertEqual(order.lines.get(product=self.shipping_product).unit_price, Decimal("5.74"))
        # basisproduct wel gekort
        self.assertEqual(order.lines.get(product=self.product1).unit_price, Decimal("3.80"))

    def test_shipping_discounted_when_toggle_on(self) -> None:
        order = self._delivery_order(self._account(pct=Decimal("5"), shipping=True))
        # 5.74 - 5% = 5.453 -> 5.45
        self.assertEqual(order.lines.get(product=self.shipping_product).unit_price, Decimal("5.45"))


class CreatePickupOrderTests(OrderServiceTestBase):
    """Tests for creating pickup orders."""

    def test_create_pickup_order(self) -> None:
        """Pickup order with 2 products creates correct totals."""
        lines = [
            OrderLineInput(product_id=self.product1.pk, quantity=2),
            OrderLineInput(product_id=self.product2.pk, quantity=1),
        ]
        pickup_date = date(2026, 2, 15)

        order, token = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=pickup_date,
            pickup_location=self.location,
            tenant=self.tenant,
        )

        self.assertEqual(order.fulfilment_type, "pickup")
        self.assertEqual(order.pickup_date, pickup_date)
        self.assertEqual(order.pickup_location, self.location)
        self.assertEqual(order.lines.count(), 2)
        self.assertIsNotNone(token)

    def test_pickup_production_date_equals_pickup_date(self) -> None:
        """Pickup order has production_date equal to pickup_date."""
        pickup_date = date(2026, 2, 15)
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=pickup_date,
            pickup_location=self.location,
            tenant=self.tenant,
        )

        self.assertEqual(order.production_date, pickup_date)

    def test_pickup_production_date_with_lead_days(self) -> None:
        """With 1 lead day, production_date is pickup_date minus 1."""
        self.tenant.production_lead_days = 1
        self.tenant.save()

        pickup = date(2026, 3, 15)
        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product1.pk, quantity=1)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=pickup,
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertEqual(order.production_date, date(2026, 3, 14))

    def test_pickup_requires_date_and_location(self) -> None:
        """Pickup order without date raises ValueError."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=None,
                pickup_location=self.location,
                tenant=self.tenant,
            )
        self.assertIn("pickup_date", str(ctx.exception))

        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=date(2026, 2, 15),
                pickup_location=None,
                tenant=self.tenant,
            )
        self.assertIn("pickup_location", str(ctx.exception))


class CreateDeliveryOrderTests(OrderServiceTestBase):
    """Tests for creating delivery orders."""

    def test_create_delivery_order(self) -> None:
        """Delivery order with shipping address works."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, token = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="delivery",
            payment_method="mollie",
            delivery_date=date(2026, 5, 1),
            shipping_address=self.shipping_address,
            tenant=self.tenant,
        )

        self.assertEqual(order.fulfilment_type, "delivery")
        self.assertIsNone(order.pickup_date)
        self.assertIsNone(order.pickup_location)
        self.assertEqual(order.delivery_date, date(2026, 5, 1))
        self.assertEqual(order.billing_name, "Jan Jansen")
        self.assertEqual(order.shipping_city, "Amsterdam")

    def test_delivery_adds_shipping_line(self) -> None:
        """Delivery order adds shipping fee line."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="delivery",
            payment_method="mollie",
            delivery_date=date(2026, 5, 1),
            shipping_address=self.shipping_address,
            tenant=self.tenant,
        )

        self.assertEqual(order.lines.count(), 2)
        shipping_line = order.lines.filter(product__is_shipping_fee=True).first()
        self.assertIsNotNone(shipping_line)
        assert shipping_line is not None
        self.assertEqual(shipping_line.quantity, 1)

    def test_delivery_production_date_derived_from_delivery_date(self) -> None:
        """Delivery order: production_date = delivery_date - production_lead_days."""
        from datetime import timedelta

        self.tenant.production_lead_days = 2
        self.tenant.save(update_fields=["production_lead_days"])

        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]
        delivery = date(2026, 5, 8)

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="delivery",
            payment_method="mollie",
            delivery_date=delivery,
            shipping_address=self.shipping_address,
            tenant=self.tenant,
        )

        self.assertEqual(order.delivery_date, delivery)
        self.assertEqual(order.production_date, delivery - timedelta(days=2))

    def test_delivery_requires_delivery_date(self) -> None:
        """Delivery order without delivery_date raises ValueError (fail-closed)."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="delivery",
                payment_method="mollie",
                shipping_address=self.shipping_address,
                tenant=self.tenant,
            )
        self.assertIn("delivery_date", str(ctx.exception))

    def test_delivery_requires_shipping_address(self) -> None:
        """Delivery order without shipping address raises ValueError."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="delivery",
                payment_method="mollie",
                delivery_date=date(2026, 5, 1),
                shipping_address=None,
                tenant=self.tenant,
            )
        self.assertIn("shipping_address", str(ctx.exception))

    def test_missing_shipping_product_raises_error(self) -> None:
        """Delivery without shipping product configured raises ValueError."""
        # Deactivate shipping product
        self.shipping_product.is_active = False
        self.shipping_product.save()

        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="delivery",
                payment_method="mollie",
                delivery_date=date(2026, 5, 1),
                shipping_address=self.shipping_address,
                tenant=self.tenant,
            )
        self.assertIn("shipping fee product", str(ctx.exception))


class CreateCounterOrderTests(OrderServiceTestBase):
    """Tests for creating counter orders."""

    def test_create_counter_order(self) -> None:
        """Counter order works without pickup date/location."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=3)]

        order, token = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )

        self.assertEqual(order.fulfilment_type, "counter")
        self.assertIsNone(order.pickup_date)
        self.assertIsNone(order.pickup_location)

    def test_counter_production_date_is_today(self) -> None:
        """Counter order has production_date = today."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )

        self.assertEqual(order.production_date, timezone.localdate())

    def test_counter_production_date_ignores_lead_days(self) -> None:
        """Counter orders always use today as production_date, regardless of lead days."""
        self.tenant.production_lead_days = 3
        self.tenant.save()

        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product1.pk, quantity=1)],
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )
        self.assertEqual(order.production_date, timezone.localdate())


class VatCalculationTests(OrderServiceTestBase):
    """Tests for VAT calculation."""

    def test_vat_calculation_9pct(self) -> None:
        """Price excl 9% BTW calculates correctly."""
        # €10.08 excl 9% -> tax = 10.08 * 0.09 = 0.91
        unit_excl, total_excl, tax = _calculate_line_prices(
            price=Decimal("10.08"),
            quantity=1,
            vat_rate=Decimal("0.09"),
        )

        self.assertEqual(unit_excl, Decimal("10.08"))
        self.assertEqual(total_excl, Decimal("10.08"))
        self.assertEqual(tax, Decimal("0.91"))

    def test_vat_calculation_21pct(self) -> None:
        """Price excl 21% BTW calculates correctly."""
        # €10.00 excl 21% -> tax = 10.00 * 0.21 = 2.10
        unit_excl, total_excl, tax = _calculate_line_prices(
            price=Decimal("10.00"),
            quantity=1,
            vat_rate=Decimal("0.21"),
        )

        self.assertEqual(unit_excl, Decimal("10.00"))
        self.assertEqual(total_excl, Decimal("10.00"))
        self.assertEqual(tax, Decimal("2.10"))

    def test_vat_calculation_with_quantity(self) -> None:
        """VAT calculation with quantity > 1."""
        # €5.00 excl 9%, qty 3 -> total = 15.00, tax = 1.35
        unit_excl, total_excl, tax = _calculate_line_prices(
            price=Decimal("5.00"),
            quantity=3,
            vat_rate=Decimal("0.09"),
        )

        self.assertEqual(unit_excl, Decimal("5.00"))
        self.assertEqual(total_excl, Decimal("15.00"))
        self.assertEqual(tax, Decimal("1.35"))

    def test_vat_rounding(self) -> None:
        """VAT calculation handles rounding correctly."""
        # €3.33 excl 9%, qty 3 -> edge case for rounding
        unit_excl, total_excl, tax = _calculate_line_prices(
            price=Decimal("3.33"),
            quantity=3,
            vat_rate=Decimal("0.09"),
        )

        # 3.33 * 3 = 9.99
        self.assertEqual(unit_excl, Decimal("3.33"))
        self.assertEqual(total_excl, Decimal("9.99"))
        # 9.99 * 0.09 = 0.8991 -> 0.90
        self.assertEqual(tax, Decimal("0.90"))

    def test_wholesale_pricing(self) -> None:
        """Order with wholesale pricing calculates VAT on top."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            price_category_slug="wholesale",
            tenant=self.tenant,
        )

        line = order.lines.first()
        assert line is not None
        # Wholesale price is €4.00 excl, 9% VAT
        self.assertEqual(line.unit_price, Decimal("4.00"))
        self.assertEqual(line.total_price, Decimal("4.00"))
        self.assertEqual(line.total_tax, Decimal("0.36"))


class VatCalculationB2CTests(OrderServiceTestBase):
    """Tests for B2C VAT calculation (display_incl_vat=True).

    B2C: per-unit incl price is rounded first, then multiplied by qty.
    This matches what the webshop serializer shows the customer.
    """

    def test_b2c_qty1_no_difference(self) -> None:
        """Qty=1: B2C and B2B give same result (no qty multiplier)."""
        unit_excl, total_excl, tax = _calculate_line_prices(
            price=Decimal("5.50"),
            quantity=1,
            vat_rate=Decimal("0.09"),
            display_incl_vat=True,
        )
        # 5.50 * 1.09 = 5.995 → 6.00 incl
        # tax = 6.00 * 0.09 / 1.09 = 0.4954... → 0.50
        # excl = 6.00 - 0.50 = 5.50
        self.assertEqual(unit_excl, Decimal("5.50"))
        self.assertEqual(total_excl, Decimal("5.50"))
        self.assertEqual(tax, Decimal("0.50"))
        # total incl = 5.50 + 0.50 = 6.00
        self.assertEqual(total_excl + tax, Decimal("6.00"))

    def test_b2c_qty2_rounding_bug_case(self) -> None:
        """THE BUG: 5.50 excl * 1.09 = 6.00 incl, 2x = 12.00 (was 11.99)."""
        unit_excl, total_excl, tax = _calculate_line_prices(
            price=Decimal("5.50"),
            quantity=2,
            vat_rate=Decimal("0.09"),
            display_incl_vat=True,
        )
        self.assertEqual(unit_excl, Decimal("5.50"))
        # total incl must be 12.00 (matches webshop)
        self.assertEqual(total_excl + tax, Decimal("12.00"))

    def test_b2c_masteluin_qty12(self) -> None:
        """Masteluin: 4.59 excl * 1.09 = 5.00 incl, 12x = 60.00 (was 60.04)."""
        unit_excl, total_excl, tax = _calculate_line_prices(
            price=Decimal("4.59"),
            quantity=12,
            vat_rate=Decimal("0.09"),
            display_incl_vat=True,
        )
        self.assertEqual(unit_excl, Decimal("4.59"))
        self.assertEqual(total_excl + tax, Decimal("60.00"))

    def test_b2c_liberte_qty14(self) -> None:
        """Liberté: 4.13 excl * 1.09 = 4.50 incl, 14x = 63.00 (was 63.02)."""
        unit_excl, total_excl, tax = _calculate_line_prices(
            price=Decimal("4.13"),
            quantity=14,
            vat_rate=Decimal("0.09"),
            display_incl_vat=True,
        )
        self.assertEqual(unit_excl, Decimal("4.13"))
        self.assertEqual(total_excl + tax, Decimal("63.00"))

    def test_b2c_21pct_shipping(self) -> None:
        """Shipping: 6.95 excl * 1.21 = 8.41 incl, qty=1."""
        unit_excl, total_excl, tax = _calculate_line_prices(
            price=Decimal("6.95"),
            quantity=1,
            vat_rate=Decimal("0.21"),
            display_incl_vat=True,
        )
        self.assertEqual(unit_excl, Decimal("6.95"))
        self.assertEqual(total_excl + tax, Decimal("8.41"))

    def test_b2b_unchanged(self) -> None:
        """B2B (display_incl_vat=False): excl-first rounding, unchanged."""
        unit_excl, total_excl, tax = _calculate_line_prices(
            price=Decimal("5.50"),
            quantity=2,
            vat_rate=Decimal("0.09"),
            display_incl_vat=False,
        )
        self.assertEqual(unit_excl, Decimal("5.50"))
        self.assertEqual(total_excl, Decimal("11.00"))
        self.assertEqual(tax, Decimal("0.99"))

    def test_b2c_order_total_matches_webshop(self) -> None:
        """End-to-end: order total incl BTW matches webshop subtotal."""
        # Retail category has display_incl_vat=True
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=2)]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            price_category_slug="retail",
            tenant=self.tenant,
        )
        # product1 price = 5.00 excl, 9% BTW
        # unit_incl = round(5.00 * 1.09) = 5.45
        # total_incl = 5.45 * 2 = 10.90
        self.assertEqual(order.total, Decimal("10.90"))


class TrackingTokenTests(OrderServiceTestBase):
    """Tests for tracking token generation."""

    def test_tracking_token_generated(self) -> None:
        """Order has tracking token hash, function returns plaintext."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, plain_token = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )

        self.assertIsNotNone(plain_token)
        self.assertIsNotNone(order.tracking_token_hash)
        assert order.tracking_token_hash is not None
        self.assertEqual(len(order.tracking_token_hash), 64)
        self.assertNotEqual(order.tracking_token_hash, plain_token)

    def test_tracking_token_lookup(self) -> None:
        """Order can be looked up by plaintext tracking token."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, plain_token = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )

        found = Order.get_by_tracking_token(plain_token, tenant=self.tenant)
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.pk, order.pk)


class ValidationTests(OrderServiceTestBase):
    """Tests for validation errors."""

    def test_empty_lines_raises_error(self) -> None:
        """Empty lines list raises ValueError."""
        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=[],
                fulfilment_type="counter",
                payment_method="cod",
                tenant=self.tenant,
            )
        self.assertIn("at least one line", str(ctx.exception))

    def test_missing_product_price_raises_error(self) -> None:
        """Product without price in category raises ValidationError with clear message."""
        product_no_price = Product.objects.create(
            tenant=self.tenant,
            name="Geen Prijs",
            sku="NP001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        lines = [OrderLineInput(product_id=product_no_price.pk, quantity=1)]

        with self.assertRaises(ValidationError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="counter",
                payment_method="cod",
                tenant=self.tenant,
            )
        self.assertIn("Geen prijs gevonden", str(ctx.exception))

    def test_inactive_product_raises_error(self) -> None:
        """Inactive product raises ValueError."""
        self.product1.is_active = False
        self.product1.save()

        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="counter",
                payment_method="cod",
                tenant=self.tenant,
            )
        self.assertIn("not active", str(ctx.exception))

    def test_product_without_vat_category_raises_error(self) -> None:
        """Product without VAT category raises ValueError with actionable Dutch message."""
        product_no_vat = Product.objects.create(
            tenant=self.tenant,
            name="Geen BTW",
            sku="NV001",
            is_active=True,
            vat_category=None,
        )
        ProductPrice.objects.create(
            product=product_no_vat, category=self.retail, price=Decimal("5.00")
        )
        lines = [OrderLineInput(product_id=product_no_vat.pk, quantity=1)]

        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="counter",
                payment_method="cod",
                tenant=self.tenant,
            )
        self.assertIn("geen BTW-categorie", str(ctx.exception))
        self.assertIn("Geen BTW", str(ctx.exception))

    def test_nonexistent_product_raises_error(self) -> None:
        """Non-existent product ID raises ValueError."""
        lines = [OrderLineInput(product_id=99999, quantity=1)]

        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="counter",
                payment_method="cod",
                tenant=self.tenant,
            )
        self.assertIn("not found", str(ctx.exception))

    def test_invalid_price_category_raises_error(self) -> None:
        """Invalid price category slug raises ValueError."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="counter",
                payment_method="cod",
                price_category_slug="nonexistent",
                tenant=self.tenant,
            )
        self.assertIn("not found", str(ctx.exception))

    def test_variant_without_own_price_uses_parent_price(self) -> None:
        """Variant without own ProductPrice falls back to parent price."""
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            variant_name="Klein",
            sku="BR001-K",
            is_active=True,
            vat_category=self.vat_laag,
            parent=self.product1,
        )
        # No ProductPrice for variant — should use parent's retail price (5.00)
        lines = [OrderLineInput(product_id=variant.pk, quantity=2)]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )
        line = order.lines.first()
        self.assertIsNotNone(line)
        assert line is not None
        self.assertEqual(line.unit_price, Decimal("5.00"))  # excl BTW

    def test_variant_and_parent_without_price_raises_error(self) -> None:
        """Variant and parent both without price raises ValidationError."""
        parent_no_price = Product.objects.create(
            tenant=self.tenant,
            name="Nieuw Product",
            sku="NP001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Nieuw Product",
            variant_name="Groot",
            sku="NP001-G",
            is_active=True,
            vat_category=self.vat_laag,
            parent=parent_no_price,
        )
        lines = [OrderLineInput(product_id=variant.pk, quantity=1)]
        with self.assertRaises(ValidationError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="counter",
                payment_method="cod",
                tenant=self.tenant,
            )
        self.assertIn("Geen prijs gevonden", str(ctx.exception))


class OrderFieldsTests(OrderServiceTestBase):
    """Tests for order fields."""

    def test_order_number_generated(self) -> None:
        """Order number is auto-generated."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )

        self.assertIsNotNone(order.order_number)
        assert order.order_number is not None
        self.assertTrue(order.order_number.startswith("BLU-"))

    def test_is_seen_false_for_pickup_orders(self) -> None:
        """Pickup order has is_seen=False (appears in inbox)."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )

        self.assertFalse(order.is_seen)

    def test_is_seen_true_for_counter_orders(self) -> None:
        """Counter order has is_seen=True (direct sale, no inbox needed)."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )

        self.assertTrue(order.is_seen)

    def test_order_status_is_pending_for_mollie(self) -> None:
        """Order with mollie payment has 'pending' status (awaiting payment)."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="mollie",
            tenant=self.tenant,
        )

        self.assertEqual(order.status, "pending")

    def test_order_status_is_processing_for_cod(self) -> None:
        """Order with cod payment has 'processing' status (no payment needed)."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )

        self.assertEqual(order.status, "processing")

    def test_pickup_no_shipping_line(self) -> None:
        """Pickup order does not have shipping line."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )

        shipping_line = order.lines.filter(product__is_shipping_fee=True).first()
        self.assertIsNone(shipping_line)

    def test_order_totals_calculated(self) -> None:
        """Order totals are correctly calculated from lines."""
        lines = [
            OrderLineInput(product_id=self.product1.pk, quantity=2),  # €5.00 x 2 = €10.00 incl
            OrderLineInput(product_id=self.product2.pk, quantity=1),  # €25.00 incl
        ]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )

        # Both products are 9% VAT (laag)
        # product1: €5.00 incl -> €4.59 excl, €0.41 tax per unit, qty 2 -> €9.18 + €0.82
        # product2: €25.00 incl -> €22.94 excl, €2.06 tax
        # Total incl = (9.18 + 0.83) + (22.94 + 2.06) = 10.01 + 25.00 = 35.01
        # But let me verify the actual calculation...

        # Actually the total should be sum of (total_price + total_tax) for all lines
        expected_total = sum(
            (line.total_price or Decimal("0")) + (line.total_tax or Decimal("0"))
            for line in order.lines.all()
        )
        expected_tax = sum(line.total_tax or Decimal("0") for line in order.lines.all())

        self.assertEqual(order.total, expected_total)
        self.assertEqual(order.total_tax, expected_tax)
        assert order.total is not None
        assert order.total_tax is not None
        self.assertGreater(order.total, Decimal("0"))
        self.assertGreater(order.total_tax, Decimal("0"))

    def test_notes_saved(self) -> None:
        """Order notes are saved."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            notes="Test notitie",
            tenant=self.tenant,
        )

        self.assertEqual(order.notes, "Test notitie")


class MinimumOrderAmountTests(OrderServiceTestBase):
    """Tests for minimum order amount validation."""

    def setUp(self) -> None:
        super().setUp()

    def test_order_below_minimum_raises_error(self) -> None:
        """Order total below minimum_order_amount raises ValueError."""
        self.tenant.minimum_order_amount = Decimal("50.00")
        self.tenant.save()

        # product1 = €5.00, qty 1 → total €5.00 < €50.00
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=date(2026, 2, 15),
                pickup_location=self.location,
                tenant=self.tenant,
            )
        self.assertIn("minimale bestelbedrag", str(ctx.exception))

    def test_order_above_minimum_succeeds(self) -> None:
        """Order total above minimum_order_amount succeeds."""
        self.tenant.minimum_order_amount = Decimal("5.00")
        self.tenant.save()

        # product2 = €25.00 → total > €5.00
        lines = [OrderLineInput(product_id=self.product2.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )

        self.assertIsNotNone(order)
        self.assertGreater(order.total, Decimal("5.00"))

    def test_no_minimum_set_succeeds(self) -> None:
        """No minimum_order_amount (None) allows any order."""
        self.tenant.minimum_order_amount = None
        self.tenant.save()

        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )

        self.assertIsNotNone(order)

    def test_minimum_zero_allows_any_order(self) -> None:
        """minimum_order_amount of 0.00 effectively means no minimum."""
        self.tenant.minimum_order_amount = Decimal("0.00")
        self.tenant.save()

        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )

        self.assertIsNotNone(order)

    def test_order_exactly_at_minimum_succeeds(self) -> None:
        """Order total exactly equal to minimum_order_amount succeeds."""
        # product1 = €5.00 excl BTW -> total incl = 5.00 + 0.45 = 5.45
        self.tenant.minimum_order_amount = Decimal("5.45")
        self.tenant.save()

        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )

        self.assertIsNotNone(order)
        self.assertEqual(order.total, Decimal("5.45"))

    def test_order_below_minimum_no_order_in_db(self) -> None:
        """Order below minimum creates no Order in DB (transaction rollback)."""
        self.tenant.minimum_order_amount = Decimal("50.00")
        self.tenant.save()

        initial_count = Order.objects.count()
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        with self.assertRaises(ValueError):
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=date(2026, 2, 15),
                pickup_location=self.location,
                tenant=self.tenant,
            )

        self.assertEqual(Order.objects.count(), initial_count)


class MinimumOrderCascadeTests(OrderServiceTestBase):
    """Tests for minimum order amount validation via threshold cascade."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.minimum_order_amount = Decimal("50.00")
        self.tenant.save()

    def test_minimum_from_category(self) -> None:
        """Category minimum_order_amount is used instead of tenant value."""
        self.retail.minimum_order_amount = Decimal("20.00")
        self.retail.save()

        # product2 = €25.00 → above category minimum (20), below tenant (50)
        lines = [OrderLineInput(product_id=self.product2.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertIsNotNone(order)

    def test_minimum_from_account_override(self) -> None:
        """Account override minimum is used instead of category/tenant."""
        self.retail.minimum_order_amount = Decimal("20.00")
        self.retail.save()

        user = User.objects.create_user(username="acc_min", password="testpass")
        self.customer.price_category = self.retail
        self.customer.save(update_fields=["price_category"])
        account = CustomerAccount.objects.create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            minimum_order_amount_override=Decimal("30.00"),
        )

        # product2 = €25.00 → below account minimum (30)
        lines = [OrderLineInput(product_id=self.product2.pk, quantity=1)]

        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=lines,
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=date(2026, 2, 15),
                pickup_location=self.location,
                tenant=self.tenant,
                account=account,
            )
        self.assertIn("30.00", str(ctx.exception))

    def test_no_minimum_no_block(self) -> None:
        """All thresholds None allows any order amount."""
        self.tenant.minimum_order_amount = None
        self.tenant.save()

        # product1 = €5.00
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]

        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertIsNotNone(order)


class BillingDefaultsTests(OrderServiceTestBase):
    """Tests for _apply_billing_defaults filling billing fields from Customer."""

    def test_pickup_order_business_customer_has_billing_company(self) -> None:
        """Kassa-pickup-order voor zakelijke klant: billing_company gevuld."""
        self.customer.company_name = "Bakkerij BV"
        self.customer.vat_id = "NL123456789B01"
        self.customer.kvk_number = "12345678"
        self.customer.save()

        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertEqual(order.billing_company, "Bakkerij BV")
        self.assertEqual(order.billing_name, "Test Klant")
        self.assertEqual(order.billing_email, "test@example.com")
        self.assertEqual(order.billing_vat_id, "NL123456789B01")
        self.assertEqual(order.billing_kvk_number, "12345678")

    def test_pickup_order_retail_customer_empty_billing(self) -> None:
        """Kassa-pickup-order voor particuliere klant: geen bedrijfsgegevens."""
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertEqual(order.billing_company, "")
        self.assertEqual(order.billing_name, "Test Klant")

    def test_counter_order_has_billing_defaults(self) -> None:
        """Kassa-counter-order: billing_company vanuit Customer."""
        self.customer.company_name = "Toonbank BV"
        self.customer.save()

        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )
        self.assertEqual(order.billing_company, "Toonbank BV")

    def test_delivery_order_form_data_wins(self) -> None:
        """Kassa-delivery-order: form-data wint, defaults vullen niet over."""
        self.customer.company_name = "Customer BV"
        self.customer.save()

        shipping_address = dict(self.shipping_address)
        shipping_address["billing_company"] = "Form BV"

        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="delivery",
            payment_method="cod",
            delivery_date=date(2026, 5, 1),
            shipping_address=shipping_address,
            tenant=self.tenant,
        )
        self.assertEqual(order.billing_company, "Form BV")

    def test_pickup_order_with_billing_address_copies_address_fields(self) -> None:
        """Klant met billing Address: adresregels gekopieerd naar Order."""
        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_BILLING,
            company="Bakkerij BV",
            address_1="Stationsplein 4",
            address_2="Etage 2",
            postcode="3511 ED",
            city="Utrecht",
            country="NL",
        )

        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )

        self.assertEqual(order.billing_address_1, "Stationsplein 4")
        self.assertEqual(order.billing_address_2, "Etage 2")
        self.assertEqual(order.billing_postcode, "3511 ED")
        self.assertEqual(order.billing_city, "Utrecht")
        self.assertEqual(order.billing_country, "NL")

    def test_pickup_order_without_billing_address_no_crash(self) -> None:
        """Klant zonder billing Address: adresregels blijven leeg, geen crash."""
        # Geen Address aangemaakt voor self.customer
        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
        )

        self.assertEqual(order.billing_address_1, "")
        self.assertEqual(order.billing_postcode, "")
        self.assertEqual(order.billing_city, "")

    def test_delivery_order_existing_address_not_overwritten(self) -> None:
        """Delivery met al gevulde billing_address_1: wordt niet overschreven."""
        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_BILLING,
            address_1="Klantenstraat 99",
            postcode="9999ZZ",
            city="Klantstad",
            country="NL",
        )

        shipping_address = dict(self.shipping_address)
        shipping_address["billing_address_1"] = "Hoofdstraat 1"
        shipping_address["billing_postcode"] = "1234AB"
        shipping_address["billing_city"] = "Amsterdam"
        shipping_address["billing_country"] = "NL"

        lines = [OrderLineInput(product_id=self.product1.pk, quantity=1)]
        order, _ = create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="delivery",
            payment_method="cod",
            delivery_date=date(2026, 5, 1),
            shipping_address=shipping_address,
            tenant=self.tenant,
        )

        # Form-data wint, Address wordt niet overschreven
        self.assertEqual(order.billing_address_1, "Hoofdstraat 1")
        self.assertEqual(order.billing_postcode, "1234AB")
        self.assertEqual(order.billing_city, "Amsterdam")
