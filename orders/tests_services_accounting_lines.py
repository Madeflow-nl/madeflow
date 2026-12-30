"""Tests voor orders.services.accounting_lines: regels per btw-tarief x grootboek.

Pure functie, geen DB-objecten nodig. Kern-invariant: per tarief sluiten de
som van de grondslag en de som van de btw exact op de canonieke breakdown.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from orders.services.accounting_lines import (
    AccountingLine,
    LedgerGroup,
    build_accounting_lines,
    canonical_from_vat_breakdown,
    revenue_account_for,
    revenue_rate_key,
    uses_revenue_per_rate,
)

NINE = Decimal("0.0900")
TWENTYONE = Decimal("0.2100")


def _sums_by_rate(lines: list[AccountingLine]) -> dict[Decimal, tuple[Decimal, Decimal]]:
    out: dict[Decimal, tuple[Decimal, Decimal]] = {}
    for line in lines:
        base, vat = out.get(line.rate, (Decimal("0.00"), Decimal("0.00")))
        out[line.rate] = (base + line.base, vat + line.vat)
    return out


class BuildAccountingLinesTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()

    def test_sum_per_rate_equals_canonical(self) -> None:
        groups = [
            LedgerGroup("8001", NINE, Decimal("266.45")),
            LedgerGroup("0000", NINE, Decimal("6.42")),
            LedgerGroup("8002", TWENTYONE, Decimal("10.00")),
        ]
        canonical = {
            NINE: (Decimal("272.87"), Decimal("24.56")),
            TWENTYONE: (Decimal("10.00"), Decimal("2.10")),
        }
        lines = build_accounting_lines(groups, canonical)
        self.assertEqual(_sums_by_rate(lines), canonical)

    def test_rest_lands_on_last_line_in_rate_order(self) -> None:
        """Volgorde: tarief, dan grootboekcode; de laatste regel krijgt de rest."""
        groups = [
            LedgerGroup("8003", NINE, Decimal("1.00")),
            LedgerGroup("8001", NINE, Decimal("1.00")),
            LedgerGroup("8002", NINE, Decimal("1.00")),
        ]
        lines = build_accounting_lines(groups, {NINE: (Decimal("3.00"), Decimal("0.10"))})
        self.assertEqual([line.ledger_category for line in lines], ["8001", "8002", "8003"])
        self.assertEqual(
            [line.vat for line in lines], [Decimal("0.03"), Decimal("0.03"), Decimal("0.04")]
        )

    def test_single_group_gets_canonical_amounts(self) -> None:
        lines = build_accounting_lines(
            [LedgerGroup("8001", NINE, Decimal("100.00"))],
            {NINE: (Decimal("100.00"), Decimal("9.00"))},
        )
        self.assertEqual(len(lines), 1)
        self.assertEqual(
            (lines[0].base, lines[0].vat, lines[0].incl),
            (Decimal("100.00"), Decimal("9.00"), Decimal("109.00")),
        )

    def test_incl_mode_base_is_redistributed(self) -> None:
        """Factuur in de incl-stand: canonieke base wijkt af van de som van de groepen."""
        groups = [
            LedgerGroup("8001", NINE, Decimal("1.83")),
            LedgerGroup("8010", NINE, Decimal("1.84")),
        ]
        canonical = {NINE: (Decimal("3.66"), Decimal("0.34"))}
        lines = build_accounting_lines(groups, canonical)
        self.assertEqual(_sums_by_rate(lines), canonical)
        self.assertEqual(sum((line.incl for line in lines), Decimal("0.00")), Decimal("4.00"))

    def test_zero_rate_has_no_vat(self) -> None:
        lines = build_accounting_lines(
            [LedgerGroup("8003", Decimal("0.00"), Decimal("12.50"))],
            {Decimal("0.00"): (Decimal("12.50"), Decimal("0.00"))},
        )
        self.assertEqual((lines[0].base, lines[0].vat), (Decimal("12.50"), Decimal("0.00")))

    def test_negative_correction_closes_and_keeps_sign(self) -> None:
        groups = [
            LedgerGroup("8001", NINE, Decimal("-1.00")),
            LedgerGroup("0000", NINE, Decimal("-2.00")),
        ]
        canonical = {NINE: (Decimal("-3.00"), Decimal("-0.27"))}
        lines = build_accounting_lines(groups, canonical)
        self.assertEqual(_sums_by_rate(lines), canonical)
        self.assertTrue(all(line.vat <= 0 and line.base < 0 for line in lines))

    def test_rate_notation_matches_by_value(self) -> None:
        """0.09 in de groep matcht 0.0900 in de canonieke breakdown."""
        lines = build_accounting_lines(
            [LedgerGroup("8001", Decimal("0.09"), Decimal("10.00"))],
            {NINE: (Decimal("10.00"), Decimal("0.90"))},
        )
        self.assertEqual(lines[0].vat, Decimal("0.90"))

    def test_duplicate_groups_are_merged(self) -> None:
        groups = [
            LedgerGroup("8001", NINE, Decimal("4.00")),
            LedgerGroup("8001", NINE, Decimal("6.00")),
        ]
        lines = build_accounting_lines(groups, {NINE: (Decimal("10.00"), Decimal("0.90"))})
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].base, Decimal("10.00"))

    def test_opposite_groups_summing_to_zero_keep_own_base(self) -> None:
        groups = [
            LedgerGroup("8001", NINE, Decimal("1.00")),
            LedgerGroup("8002", NINE, Decimal("-1.00")),
        ]
        lines = build_accounting_lines(groups, {NINE: (Decimal("0.00"), Decimal("0.00"))})
        self.assertEqual([line.base for line in lines], [Decimal("1.00"), Decimal("-1.00")])
        self.assertEqual([line.vat for line in lines], [Decimal("0.00"), Decimal("0.00")])

    def test_rate_without_canonical_fails_closed(self) -> None:
        with self.assertRaises(ValueError):
            build_accounting_lines(
                [LedgerGroup("8002", TWENTYONE, Decimal("5.00"))],
                {NINE: (Decimal("5.00"), Decimal("0.45"))},
            )

    def test_canonical_vat_without_groups_fails_closed(self) -> None:
        with self.assertRaises(ValueError):
            build_accounting_lines(
                [LedgerGroup("8001", NINE, Decimal("5.00"))],
                {
                    NINE: (Decimal("5.00"), Decimal("0.45")),
                    TWENTYONE: (Decimal("1.00"), Decimal("0.21")),
                },
            )

    def test_output_is_decimal_only(self) -> None:
        lines = build_accounting_lines(
            [LedgerGroup("8001", NINE, Decimal("7.00"))], {NINE: (Decimal("7.00"), Decimal("0.63"))}
        )
        for line in lines:
            self.assertIsInstance(line.base, Decimal)
            self.assertIsInstance(line.vat, Decimal)
            self.assertIsInstance(line.rate, Decimal)


class CanonicalFromVatBreakdownTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()

    def test_converts_string_fields_to_decimal(self) -> None:
        canonical = canonical_from_vat_breakdown(
            [
                {"rate": "0.0900", "base": "272.87", "amount": "24.56"},
                {"rate": "0.2100", "base": "10.00", "amount": "2.10"},
            ]
        )
        self.assertEqual(
            canonical,
            {
                NINE: (Decimal("272.87"), Decimal("24.56")),
                TWENTYONE: (Decimal("10.00"), Decimal("2.10")),
            },
        )

    def test_percentage_notation_is_normalised(self) -> None:
        canonical = canonical_from_vat_breakdown(
            [{"rate": "9.00", "base": "1.00", "amount": "0.09"}]
        )
        self.assertEqual(canonical, {NINE: (Decimal("1.00"), Decimal("0.09"))})

    def test_unparseable_rate_fails_closed(self) -> None:
        with self.assertRaises(ValueError):
            canonical_from_vat_breakdown([{"rate": "", "base": "1.00", "amount": "0.09"}])


class RevenueAccountForTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()

    def test_rate_key(self) -> None:
        self.assertEqual(revenue_rate_key(Decimal("0.0900")), "omzet_9")
        self.assertEqual(revenue_rate_key(Decimal("0.21")), "omzet_21")
        self.assertEqual(revenue_rate_key(Decimal("0.00")), "omzet_0")

    def test_category_mode_without_rate_keys(self) -> None:
        mapping = {"8001": "acc-laag", "8002": "acc-hoog"}
        self.assertFalse(uses_revenue_per_rate(mapping))
        self.assertEqual(revenue_account_for(mapping, "8002", NINE), "acc-hoog")

    def test_rate_mode_ignores_category(self) -> None:
        """Taart van 9% in Diversen (8002 -> Hoog) landt per tarief op Omzet Laag."""
        mapping = {"8002": "acc-hoog", "omzet_9": "acc-laag", "omzet_21": "acc-hoog"}
        self.assertTrue(uses_revenue_per_rate(mapping))
        self.assertEqual(revenue_account_for(mapping, "8002", NINE), "acc-laag")
        self.assertEqual(revenue_account_for(mapping, "8010", TWENTYONE), "acc-hoog")

    def test_rate_mode_missing_rate_fails_closed(self) -> None:
        with self.assertRaises(ValueError):
            revenue_account_for({"omzet_9": "acc-laag"}, "8002", TWENTYONE)

    def test_category_mode_missing_or_empty_code_fails_closed(self) -> None:
        with self.assertRaises(ValueError):
            revenue_account_for({"8001": "acc-laag"}, "8099", NINE)
        with self.assertRaises(ValueError):
            revenue_account_for({"8001": ""}, "8001", NINE)
