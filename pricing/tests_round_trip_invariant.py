"""CI round-trip invariant guards voor BTW-precisie.

Drie aparte testklassen die structureel falen als BTW-round-trip-precisie
ergens regresseert. Loud-failure-vangnet voor toekomstige refactors:

1. RoundTripHelperTests: helper-precisie blijft kloppen voor bekende cases.
2. RoundTripDBInvariantTests: DB-fixture round-trip blijft binnen tolerance.
3. PrecisionLockedTests: model-meta-precisie staat vast (geen stille verlaging).

Zie ADR-0006 voor de canon-regel.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from core.test_base import MadeFlowTestCase
from orders.models import OrderLine
from pricing.services import resolve_price
from pricing.utils import incl_to_excl, price_excl_to_incl, quantize_for_display
from products.models import Product, ProductOption, ProductPrice
from products.services.pricing_write import set_product_price

# Bekende incl-bedragen voor round-trip-test. Per case: (incl_input, rate).
KNOWN_CASES = [
    (Decimal("0.01"), Decimal("0.09")),
    (Decimal("0.05"), Decimal("0.09")),
    (Decimal("0.99"), Decimal("0.09")),
    (Decimal("1.00"), Decimal("0.09")),
    (Decimal("2.00"), Decimal("0.09")),
    (Decimal("5.00"), Decimal("0.09")),
    (Decimal("9.99"), Decimal("0.09")),
    (Decimal("99.99"), Decimal("0.09")),
    (Decimal("999.99"), Decimal("0.09")),
    (Decimal("9999.99"), Decimal("0.09")),
    (Decimal("0.01"), Decimal("0.21")),
    (Decimal("0.05"), Decimal("0.21")),
    (Decimal("0.99"), Decimal("0.21")),
    (Decimal("1.00"), Decimal("0.21")),
    (Decimal("2.00"), Decimal("0.21")),
    (Decimal("5.00"), Decimal("0.21")),
    (Decimal("9.99"), Decimal("0.21")),
    (Decimal("99.99"), Decimal("0.21")),
    (Decimal("999.99"), Decimal("0.21")),
    (Decimal("9999.99"), Decimal("0.21")),
]


class RoundTripHelperTests(SimpleTestCase):
    """Helper-precisie blijft kloppen voor bekende cases (zie ADR-0006)."""

    def test_helper_round_trip_known_values(self) -> None:
        """Bewijs voor 20 cases (10 bedragen x 2 rates):

        incl -> incl_to_excl (6-decimal) -> price_excl_to_incl (2-decimal incl)
        moet weer incl opleveren. Falt loud als helpers ergens hun gedrag
        veranderen (ROUND_HALF_UP -> ROUND_DOWN bijv).
        """
        for incl_input, rate in KNOWN_CASES:
            with self.subTest(incl=incl_input, rate=rate):
                excl_stored = incl_to_excl(incl_input, rate)
                incl_back = price_excl_to_incl(excl_stored, rate)
                self.assertEqual(
                    incl_back,
                    incl_input,
                    f"Round-trip drift voor {incl_input} @ {rate * 100}%: "
                    f"opslag {excl_stored}, terug {incl_back}",
                )


class RoundTripDBInvariantTests(MadeFlowTestCase):
    """DB-fixture round-trip blijft binnen tolerance (display-rand-veilig)."""

    def test_db_invariant_klant_input_round_trips(self) -> None:
        """Klant tikt incl -> server slaat excl op -> display toont zelfde incl.

        Dit is de invariant die de BTW round-trip permanent oplost. Service
        gebruikt `incl_to_excl` (6-decimal storage), display gebruikt
        `price_excl_to_incl` (2-decimal output). Round-trip moet exact zijn.
        """
        product = Product.objects.create(
            tenant=self.tenant, name="RoundTrip Brood", vat_category=self.vat_laag
        )
        rate = self.vat_laag.rate  # 0.0900
        klant_inputs_incl = [
            Decimal("0.50"),
            Decimal("2.00"),
            Decimal("4.50"),
            Decimal("9.99"),
            Decimal("99.99"),
        ]
        for incl_input in klant_inputs_incl:
            # Simuleer service-write: bakker tikt incl, server slaat excl op.
            excl_stored = incl_to_excl(incl_input, rate)
            pp = ProductPrice.objects.create(
                product=product, category=self.price_category, price=excl_stored
            )
            with self.subTest(incl=incl_input):
                # Display: server returnt incl via price_excl_to_incl.
                incl_displayed = price_excl_to_incl(pp.price, rate)
                self.assertEqual(
                    incl_displayed,
                    incl_input,
                    f"Round-trip drift voor klant-input {incl_input}: "
                    f"opslag {pp.price}, display {incl_displayed}",
                )
            pp.delete()

    def test_db_invariant_variant_own_price_round_trips(self) -> None:
        """Variant met eigen prijs round-trippt net als een hoofdproduct.

        Schrijft via de service-deur (incl-input -> 6-decimal excl) en leest
        terug via resolve_price; price_excl_to_incl moet exact de input geven.
        """
        parent = Product.objects.create(
            tenant=self.tenant, name="RoundTrip Hoofdtaart", vat_category=self.vat_laag
        )
        variant = Product.objects.create(
            tenant=self.tenant,
            name="RoundTrip Halve taart",
            vat_category=self.vat_laag,
            parent=parent,
        )
        rate = self.vat_laag.rate
        for incl_input in [Decimal("0.50"), Decimal("4.50"), Decimal("99.99")]:
            with self.subTest(incl=incl_input):
                pp, _ = set_product_price(variant, self.price_category, price_incl=incl_input)
                resolved = resolve_price(variant, self.price_category)
                assert resolved is not None
                incl_displayed = price_excl_to_incl(resolved, rate)
                self.assertEqual(
                    incl_displayed,
                    incl_input,
                    f"Variant round-trip drift voor {incl_input}: "
                    f"opslag {resolved}, display {incl_displayed}",
                )
                pp.delete()


class PrecisionLockedTests(SimpleTestCase):
    """Model-meta-precisie staat vast (geen stille verlaging in toekomst)."""

    def test_product_price_precision_is_6_decimals(self) -> None:
        field = ProductPrice._meta.get_field("price")
        self.assertEqual(field.decimal_places, 6)
        self.assertEqual(field.max_digits, 14)

    def test_product_option_price_adjustment_precision_is_6_decimals(self) -> None:
        field = ProductOption._meta.get_field("price_adjustment")
        self.assertEqual(field.decimal_places, 6)

    def test_product_custom_text_fee_precision_is_6_decimals(self) -> None:
        field = Product._meta.get_field("custom_text_fee")
        self.assertEqual(field.decimal_places, 6)

    def test_orderline_unit_price_precision_is_6_decimals(self) -> None:
        field = OrderLine._meta.get_field("unit_price")
        self.assertEqual(field.decimal_places, 6)

    def test_orderline_unit_price_incl_precision_is_2_decimals(self) -> None:
        """Snapshot-veld blijft 2-decimal (display-vorm)."""
        field = OrderLine._meta.get_field("unit_price_incl")
        self.assertEqual(field.decimal_places, 2)
        self.assertTrue(field.null, "unit_price_incl moet nullable zijn voor B2B")

    def test_orderline_custom_text_fee_incl_precision_is_2_decimals(self) -> None:
        field = OrderLine._meta.get_field("custom_text_fee_incl")
        self.assertEqual(field.decimal_places, 2)
        self.assertTrue(field.null)

    def test_orderline_total_price_blijft_2_decimal(self) -> None:
        """Display-rand: total_price blijft 2-decimal ondanks unit_price 6-decimal."""
        field = OrderLine._meta.get_field("total_price")
        self.assertEqual(field.decimal_places, 2)

    def test_quantize_for_display_returns_two_decimal(self) -> None:
        """Single source of truth voor display-rand returnt 2-decimal."""
        self.assertEqual(quantize_for_display(Decimal("1.834862")), Decimal("1.83"))
        self.assertEqual(quantize_for_display(Decimal("1.834862")).as_tuple().exponent, -2)
