"""Tests voor pricing.vat - de centrale btw-berekening.

Pure functies, geen DB: SimpleTestCase. Dekt de misbruik/edge-scenario's
uit het commitplan: 0%, leeg, gemengd, halve-cent, regressie-guard
(per-regel 37,11 vs per-tarief 37,12) en de invariant
sum(breakdown.vat) == total_vat.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from django.test import SimpleTestCase

from pricing.utils import CENTS
from pricing.vat import (
    VatLine,
    allocate_pro_rata,
    btc_eur_rate,
    compute_totals,
    compute_vat_breakdown,
    rescale_line_discount,
    share_of,
    vat_from_incl,
)

NINE = Decimal("0.09")
TWENTYONE = Decimal("0.21")
ZERO_RATE = Decimal("0.00")


class ComputeVatBreakdownTests(SimpleTestCase):
    """Per-tarief grondslag optellen, btw eenmalig afronden ROUND_HALF_UP."""

    def test_half_cent_rounds_up(self) -> None:
        """412,39 @ 9% = 37,1151 -> 37,12 (de canonieke plan-case)."""
        breakdown = compute_vat_breakdown([(Decimal("412.39"), NINE)])
        self.assertEqual(breakdown[NINE].base_excl, Decimal("412.39"))
        self.assertEqual(breakdown[NINE].vat, Decimal("37.12"))

    def test_zero_rate_no_division_no_crash(self) -> None:
        """0%-tarief: grondslag blijft, btw is 0,00, geen deling/crash."""
        breakdown = compute_vat_breakdown([(Decimal("100.00"), ZERO_RATE)])
        self.assertEqual(breakdown[ZERO_RATE].base_excl, Decimal("100.00"))
        self.assertEqual(breakdown[ZERO_RATE].vat, Decimal("0.00"))

    def test_empty_lines_empty_breakdown(self) -> None:
        """Lege regellijst: lege breakdown, geen crash."""
        self.assertEqual(compute_vat_breakdown([]), {})

    def test_mixed_rates_each_own_bucket(self) -> None:
        """9% + 21% + 0%: elk tarief een eigen bucket met eigen btw."""
        breakdown = compute_vat_breakdown(
            [
                (Decimal("100.00"), NINE),
                (Decimal("50.00"), NINE),
                (Decimal("200.00"), TWENTYONE),
                (Decimal("30.00"), ZERO_RATE),
            ]
        )
        self.assertEqual(set(breakdown), {NINE, TWENTYONE, ZERO_RATE})
        self.assertEqual(breakdown[NINE].base_excl, Decimal("150.00"))
        self.assertEqual(breakdown[NINE].vat, Decimal("13.50"))
        self.assertEqual(breakdown[TWENTYONE].base_excl, Decimal("200.00"))
        self.assertEqual(breakdown[TWENTYONE].vat, Decimal("42.00"))
        self.assertEqual(breakdown[ZERO_RATE].vat, Decimal("0.00"))

    def test_per_rate_sums_grondslag_before_rounding(self) -> None:
        """Twee 9%-regels samen afgerond, niet elk los: 0,61+0,61+0,61.

        Per regel: 0,61*0,09 = 0,0549 -> 0,05, drie keer = 0,15.
        Per tarief: 1,83*0,09 = 0,1647 -> 0,16. De centrale module geeft 0,16.
        """
        breakdown = compute_vat_breakdown([(Decimal("0.61"), NINE)] * 3)
        self.assertEqual(breakdown[NINE].base_excl, Decimal("1.83"))
        self.assertEqual(breakdown[NINE].vat, Decimal("0.16"))

    def test_vatline_namedtuple_accepted(self) -> None:
        """VatLine is een leesbare alias en werkt naast kale tuples."""
        breakdown = compute_vat_breakdown([VatLine(Decimal("412.39"), NINE)])
        self.assertEqual(breakdown[NINE].vat, Decimal("37.12"))

    def test_breakdown_sorted_by_rate(self) -> None:
        """Output is deterministisch gesorteerd op tarief, ongeacht invoervolgorde."""
        breakdown = compute_vat_breakdown(
            [(Decimal("10.00"), TWENTYONE), (Decimal("10.00"), ZERO_RATE), (Decimal("10.00"), NINE)]
        )
        self.assertEqual(list(breakdown), [ZERO_RATE, NINE, TWENTYONE])


class RegressionGuardTests(SimpleTestCase):
    """Het 5e-drama-anker: per-regel-afronding wijkt een cent af van per-tarief."""

    def test_per_regel_3711_vs_per_tarief_3712(self) -> None:
        """Dezelfde regels: per-regel optellen geeft 37,11, per-tarief 37,12.

        411,78 @ 9% = 37,0602 -> 37,06; 0,61 @ 9% = 0,0549 -> 0,05.
        Per-regel som = 37,11. Per-tarief: 412,39 @ 9% = 37,1151 -> 37,12.
        De centrale module MOET 37,12 geven (per tarief over het totaal).
        """
        lines = [(Decimal("411.78"), NINE), (Decimal("0.61"), NINE)]

        # De oude, foute methode: elk regelbedrag apart afronden en optellen.
        per_regel = sum(
            ((base * rate).quantize(CENTS, rounding=ROUND_HALF_UP) for base, rate in lines),
            Decimal("0.00"),
        )
        self.assertEqual(per_regel, Decimal("37.11"))

        # De centrale module: per tarief over het totaal.
        breakdown = compute_vat_breakdown(lines)
        self.assertEqual(breakdown[NINE].vat, Decimal("37.12"))
        self.assertNotEqual(breakdown[NINE].vat, per_regel)


class ComputeTotalsTests(SimpleTestCase):
    """Totalen leiden af uit de breakdown; geen tweede afrondingsplek."""

    def test_empty_lines_zero_totals(self) -> None:
        """Lege lijst: alle totalen 0,00."""
        self.assertEqual(
            compute_totals([]),
            (Decimal("0.00"), Decimal("0.00"), Decimal("0.00")),
        )

    def test_totals_mixed_rates(self) -> None:
        """total_excl = som grondslag, total_vat = som per-tarief-btw, incl = som."""
        lines = [
            (Decimal("150.00"), NINE),
            (Decimal("200.00"), TWENTYONE),
            (Decimal("30.00"), ZERO_RATE),
        ]
        total_excl, total_vat, total_incl = compute_totals(lines)
        self.assertEqual(total_excl, Decimal("380.00"))
        self.assertEqual(total_vat, Decimal("55.50"))  # 13,50 + 42,00 + 0,00
        self.assertEqual(total_incl, Decimal("435.50"))

    def test_invariant_breakdown_sum_equals_total_vat(self) -> None:
        """sum(breakdown.vat) == total_vat altijd, ook bij halve-cent-regels."""
        lines = [
            (Decimal("412.39"), NINE),
            (Decimal("0.61"), NINE),
            (Decimal("99.99"), TWENTYONE),
            (Decimal("12.34"), ZERO_RATE),
        ]
        breakdown = compute_vat_breakdown(lines)
        _, total_vat, _ = compute_totals(lines)
        self.assertEqual(sum(b.vat for b in breakdown.values()), total_vat)


class InclStandTests(SimpleTestCase):
    """Incl-stand (B2C): bedrag is incl btw, btw eruit halen per tarief.

    btw = som-incl x tarief/(1+tarief), basis = som-incl - btw. Het
    incl-totaal blijft exact gelijk aan wat de klant betaalde.
    """

    def test_two_euro_keeps_paid_total(self) -> None:
        """EUR 2,00 incl @ 9%: btw 0,17, basis 1,83, totaal 2,00 (NIET 0,16/1,99)."""
        breakdown = compute_vat_breakdown([(Decimal("2.00"), NINE)], prices_include_vat=True)
        self.assertEqual(breakdown[NINE].vat, Decimal("0.17"))
        self.assertEqual(breakdown[NINE].base_excl, Decimal("1.83"))
        total_excl, total_vat, total_incl = compute_totals(
            [(Decimal("2.00"), NINE)], prices_include_vat=True
        )
        self.assertEqual(total_incl, Decimal("2.00"))
        self.assertEqual(total_vat, Decimal("0.17"))
        self.assertEqual(total_excl, Decimal("1.83"))

    def test_excl_stand_would_lose_a_cent(self) -> None:
        """Contrast: dezelfde 1,83 in de excl-stand geeft 0,16/1,99 (de bug)."""
        excl = compute_vat_breakdown([(Decimal("1.83"), NINE)], prices_include_vat=False)
        self.assertEqual(excl[NINE].vat, Decimal("0.16"))
        incl = compute_vat_breakdown([(Decimal("2.00"), NINE)], prices_include_vat=True)
        self.assertNotEqual(incl[NINE].vat, excl[NINE].vat)

    def test_mixed_incl_rates(self) -> None:
        """Gemengd incl 9% + 21%: elk tarief eruit gehaald, totaal = som incls."""
        lines = [(Decimal("2.00"), NINE), (Decimal("1.21"), TWENTYONE)]
        breakdown = compute_vat_breakdown(lines, prices_include_vat=True)
        self.assertEqual(breakdown[NINE].vat, Decimal("0.17"))
        self.assertEqual(breakdown[TWENTYONE].vat, Decimal("0.21"))
        self.assertEqual(breakdown[TWENTYONE].base_excl, Decimal("1.00"))
        _, _, total_incl = compute_totals(lines, prices_include_vat=True)
        self.assertEqual(total_incl, Decimal("3.21"))

    def test_zero_rate_incl_no_division_issue(self) -> None:
        """0%-tarief in incl-stand: btw 0, basis = bedrag, geen crash."""
        breakdown = compute_vat_breakdown([(Decimal("30.00"), ZERO_RATE)], prices_include_vat=True)
        self.assertEqual(breakdown[ZERO_RATE].vat, Decimal("0.00"))
        self.assertEqual(breakdown[ZERO_RATE].base_excl, Decimal("30.00"))

    def test_invariant_holds_in_incl_stand(self) -> None:
        """sum(breakdown.vat) == total_vat ook in de incl-stand."""
        lines = [(Decimal("2.00"), NINE), (Decimal("19.99"), NINE), (Decimal("12.10"), TWENTYONE)]
        breakdown = compute_vat_breakdown(lines, prices_include_vat=True)
        _, total_vat, _ = compute_totals(lines, prices_include_vat=True)
        self.assertEqual(sum(b.vat for b in breakdown.values()), total_vat)

    def test_b2b_excl_unchanged(self) -> None:
        """Excl-stand (default) blijft de 37,12-regressie geven, ongewijzigd."""
        lines = [(Decimal("411.78"), NINE), (Decimal("0.61"), NINE)]
        breakdown = compute_vat_breakdown(lines, prices_include_vat=False)
        self.assertEqual(breakdown[NINE].vat, Decimal("37.12"))


class AllocateProRataTests(SimpleTestCase):
    """Verdeel een bedrag naar rato, rest op de laatste: de som sluit exact."""

    def test_sum_equals_total(self) -> None:
        parts = allocate_pro_rata(
            Decimal("37.12"), [Decimal("100.00"), Decimal("250.00"), Decimal("62.39")]
        )
        self.assertEqual(sum(parts), Decimal("37.12"))

    def test_rest_lands_on_last(self) -> None:
        """0,10 over drie gelijke gewichten: 0,03 / 0,03 / 0,04."""
        parts = allocate_pro_rata(Decimal("0.10"), [Decimal("1"), Decimal("1"), Decimal("1")])
        self.assertEqual(parts, [Decimal("0.03"), Decimal("0.03"), Decimal("0.04")])

    def test_single_weight_gets_everything(self) -> None:
        self.assertEqual(allocate_pro_rata(Decimal("5.55"), [Decimal("3")]), [Decimal("5.55")])

    def test_negative_total_keeps_sign_and_closes(self) -> None:
        """Correctie: negatief totaal over negatieve gewichten."""
        parts = allocate_pro_rata(Decimal("-0.10"), [Decimal("-1"), Decimal("-1"), Decimal("-1")])
        self.assertEqual(parts, [Decimal("-0.03"), Decimal("-0.03"), Decimal("-0.04")])

    def test_zero_weights_with_nonzero_total_fails_closed(self) -> None:
        with self.assertRaises(ValueError):
            allocate_pro_rata(Decimal("0.01"), [Decimal("0"), Decimal("0")])

    def test_zero_weights_with_zero_total_gives_zeros(self) -> None:
        self.assertEqual(
            allocate_pro_rata(Decimal("0.00"), [Decimal("0"), Decimal("0")]),
            [Decimal("0.00"), Decimal("0.00")],
        )

    def test_empty_weights_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            allocate_pro_rata(Decimal("1.00"), [])


class VatFromInclTests(SimpleTestCase):
    """Btw per regel zoals Moneybird: incl x tarief/(1+tarief), ROUND_HALF_UP."""

    def test_three_euro_line_gives_25_cents(self) -> None:
        self.assertEqual(vat_from_incl(Decimal("3.00"), NINE), Decimal("0.25"))

    def test_one_euro_line_gives_8_cents(self) -> None:
        """Spike 27 sep: per regel 0,08, dus drie losse regels samen 0,24."""
        self.assertEqual(vat_from_incl(Decimal("1.00"), NINE), Decimal("0.08"))

    def test_negative_and_zero_rate(self) -> None:
        self.assertEqual(vat_from_incl(Decimal("-1.09"), NINE), Decimal("-0.09"))
        self.assertEqual(vat_from_incl(Decimal("5.00"), ZERO_RATE), Decimal("0.00"))


class BtcEurRateTests(SimpleTestCase):
    """Koude blik 17 nov (3): de koers past altijd in ``PromoRedemption.btc_eur_rate`` (8 dec.)."""

    def test_nine_or_more_decimals_round_half_up_to_eight(self) -> None:
        self.assertEqual(btc_eur_rate(Decimal("89123.123456785")), Decimal("89123.12345679"))
        self.assertEqual(
            btc_eur_rate(Decimal("91234.56789012345678901234")), Decimal("91234.56789012")
        )
        self.assertEqual(btc_eur_rate(Decimal("89123.45")), Decimal("89123.45000000"))


class ShareOfTests(SimpleTestCase):
    def test_whole_is_exact_and_part_is_pro_rata(self) -> None:
        self.assertEqual(share_of(Decimal("13.60"), 3, 3), Decimal("13.60"))
        self.assertEqual(share_of(Decimal("13.60"), 2, 3), Decimal("9.07"))
        self.assertEqual(share_of(Decimal("13.60"), 1, 3), Decimal("4.53"))

    def test_invalid_counts_fail_closed(self) -> None:
        for part, whole in ((1, 0), (-1, 3)):
            with self.subTest(part=part, whole=whole), self.assertRaises(ValueError):
                share_of(Decimal("1"), part, whole)


class RescaleLineDiscountTests(SimpleTestCase):
    """Besluit 12 (productowner, 17 nov "1a"): de korting per stuk blijft bij een ander aantal."""

    def test_scenario_two_breads_more_and_less(self) -> None:
        # 2 x 5,45 = 10,90 met 1,87 korting = 9,03; het gekorte regeltotaal rondt HALF_UP.
        korting = Decimal("1.87")
        meer = rescale_line_discount(korting, 2, 3, Decimal("16.35"))
        self.assertEqual(meer, Decimal("2.80"))  # 13,55: 4,52 bijbetalen
        minder = rescale_line_discount(korting, 2, 1, Decimal("5.45"))
        self.assertEqual(minder, Decimal("0.93"))  # 4,52 blijft, 4,51 terug: samen 9,03
        self.assertEqual(rescale_line_discount(korting, 2, 2, Decimal("10.90")), korting)

    def test_never_more_than_the_line_and_fail_closed(self) -> None:
        self.assertEqual(
            rescale_line_discount(Decimal("9.00"), 1, 2, Decimal("10.00")), Decimal("10.00")
        )
        for old, new in ((0, 1), (2, 0)):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                rescale_line_discount(Decimal("1"), old, new, Decimal("5"))
