"""Tests for pricing.utils — shared price calculation helpers."""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from pricing.utils import derived_price, incl_to_excl, price_excl_to_incl, quantize_for_display


class PriceExclToInclTests(SimpleTestCase):
    """Tests for the single source of truth: excl → incl conversion."""

    def test_9pct_rounds_up(self) -> None:
        """5.50 * 1.09 = 5.995 → 6.00 (ROUND_HALF_UP)."""
        self.assertEqual(
            price_excl_to_incl(Decimal("5.50"), Decimal("0.09")),
            Decimal("6.00"),
        )

    def test_9pct_rounds_down(self) -> None:
        """4.59 * 1.09 = 5.0031 → 5.00."""
        self.assertEqual(
            price_excl_to_incl(Decimal("4.59"), Decimal("0.09")),
            Decimal("5.00"),
        )

    def test_9pct_exact(self) -> None:
        """3.21 * 1.09 = 3.4989 → 3.50."""
        self.assertEqual(
            price_excl_to_incl(Decimal("3.21"), Decimal("0.09")),
            Decimal("3.50"),
        )

    def test_21pct(self) -> None:
        """6.95 * 1.21 = 8.4095 → 8.41."""
        self.assertEqual(
            price_excl_to_incl(Decimal("6.95"), Decimal("0.21")),
            Decimal("8.41"),
        )

    def test_zero_rate(self) -> None:
        """0% BTW → prijs ongewijzigd."""
        self.assertEqual(
            price_excl_to_incl(Decimal("5.50"), Decimal("0.00")),
            Decimal("5.50"),
        )

    def test_zero_price(self) -> None:
        """Prijs 0 → 0 ongeacht tarief."""
        self.assertEqual(
            price_excl_to_incl(Decimal("0.00"), Decimal("0.09")),
            Decimal("0.00"),
        )


# Round-trip test scenarios. Iedere case: een incl-bedrag dat klant tikt op
# een gegeven BTW-tarief. Round-trip via incl_to_excl + price_excl_to_incl
# moet weer hetzelfde incl-bedrag opleveren na quantize_for_display.
ROUND_TRIP_CASES = [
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


class InclToExclTests(SimpleTestCase):
    """Tests voor incl_to_excl: canon voor round-trip BTW. Zie ADR-0006."""

    def test_known_values_9pct(self) -> None:
        """Handmatig uitgerekende excl-waarden voor bekende incl op 9%."""
        # 2.00 / 1.09 = 1.83486238... -> 7e cijfer is 3, quantize naar 1.834862.
        self.assertEqual(
            incl_to_excl(Decimal("2.00"), Decimal("0.09")),
            Decimal("1.834862"),
        )
        # 0.99 / 1.09 = 0.90825688... -> 7e cijfer is 8, quantize naar 0.908257.
        self.assertEqual(
            incl_to_excl(Decimal("0.99"), Decimal("0.09")),
            Decimal("0.908257"),
        )
        # 5.00 / 1.09 = 4.58715596... -> 7e cijfer is 9, quantize naar 4.587156.
        self.assertEqual(
            incl_to_excl(Decimal("5.00"), Decimal("0.09")),
            Decimal("4.587156"),
        )

    def test_known_values_21pct(self) -> None:
        """Handmatig uitgerekende excl-waarden voor bekende incl op 21%."""
        # 1.00 / 1.21 = 0.82644628... -> 7e cijfer is 2, quantize naar 0.826446.
        self.assertEqual(
            incl_to_excl(Decimal("1.00"), Decimal("0.21")),
            Decimal("0.826446"),
        )
        # 2.00 / 1.21 = 1.65289256... -> 7e cijfer is 5, quantize naar 1.652893.
        self.assertEqual(
            incl_to_excl(Decimal("2.00"), Decimal("0.21")),
            Decimal("1.652893"),
        )

    def test_round_trip_back_for_all_cases(self) -> None:
        """De kern-invariant: tikt klant incl, dan ziet klant incl terug.

        Voor elk (incl, rate) paar: incl -> excl (6 decimal) -> incl (2 decimal)
        moet weer dezelfde incl-waarde zijn. Dit is wat de bug uit 2026-05-16
        permanent oplost.
        """
        for incl, rate in ROUND_TRIP_CASES:
            with self.subTest(incl=incl, rate=rate):
                excl_stored = incl_to_excl(incl, rate)
                incl_back = price_excl_to_incl(excl_stored, rate)
                self.assertEqual(
                    incl_back,
                    incl,
                    f"Round-trip drift voor {incl} op {rate * 100}%: "
                    f"opslag {excl_stored}, terug {incl_back}",
                )

    def test_output_has_six_decimals(self) -> None:
        """incl_to_excl returnt altijd 6 decimalen exponent, ongeacht input-precisie."""
        result = incl_to_excl(Decimal("2.0"), Decimal("0.09"))
        self.assertEqual(result.as_tuple().exponent, -6)

    def test_zero(self) -> None:
        """0,00 incl → 0,000000 excl op elke rate."""
        self.assertEqual(
            incl_to_excl(Decimal("0.00"), Decimal("0.21")),
            Decimal("0.000000"),
        )
        self.assertEqual(
            incl_to_excl(Decimal("0.00"), Decimal("0.09")),
            Decimal("0.000000"),
        )


class QuantizeForDisplayTests(SimpleTestCase):
    """Tests voor quantize_for_display: single source voor display-rand."""

    def test_six_decimal_to_two(self) -> None:
        """1.834862 -> 1.83 (7e en 8e cijfer afgekapt na rounding)."""
        self.assertEqual(
            quantize_for_display(Decimal("1.834862")),
            Decimal("1.83"),
        )

    def test_half_up_rounds_up(self) -> None:
        """1.835 -> 1.84 (ROUND_HALF_UP, niet bankers rounding)."""
        self.assertEqual(
            quantize_for_display(Decimal("1.835")),
            Decimal("1.84"),
        )

    def test_already_two_decimal(self) -> None:
        """Reeds 2-decimal input is no-op."""
        self.assertEqual(
            quantize_for_display(Decimal("1.83")),
            Decimal("1.83"),
        )

    def test_negative(self) -> None:
        """Negatieve waarden: ROUND_HALF_UP rondt weg van nul, dus -1.835 -> -1.84."""
        self.assertEqual(
            quantize_for_display(Decimal("-1.835")),
            Decimal("-1.84"),
        )

    def test_output_has_two_decimals(self) -> None:
        """quantize_for_display returnt altijd 2 decimalen exponent."""
        result = quantize_for_display(Decimal("5"))
        self.assertEqual(result.as_tuple().exponent, -2)


class DerivedPriceTests(SimpleTestCase):
    """Afgeleide categorie rekent op 6 decimalen, niet op centen (ADR-0006)."""

    def test_zero_discount_keeps_source_exact(self) -> None:
        """0% op 1,834862 (= 2,00 incl 9%) blijft 1,834862, dus incl weer 2,00."""
        result = derived_price(Decimal("1.834862"), Decimal("0.00"))
        self.assertEqual(result, Decimal("1.834862"))
        self.assertEqual(price_excl_to_incl(result, Decimal("0.09")), Decimal("2.00"))

    def test_discount_rounds_to_micros(self) -> None:
        """1,834862 * 0,9 = 1,6513758 -> 1,651376 (ROUND_HALF_UP)."""
        self.assertEqual(
            derived_price(Decimal("1.834862"), Decimal("10.00")),
            Decimal("1.651376"),
        )
